-- FurnAI IoT — PostgreSQL 16 + TimescaleDB 2.x
-- Sınıflandırma: müşteri (FurnAI tenant) → saha → makine → bileşen/cihaz/takım; zaman serisi makineye bağlıdır.
CREATE EXTENSION IF NOT EXISTS timescaledb;

-- ---------------------------------------------------------------- kimlik ve sınıflandırma
CREATE TABLE customers (
  id               text PRIMARY KEY,
  furnai_tenant_id text UNIQUE,                 -- FurnAI D1 tenants.id
  dealer_id        text REFERENCES customers(id),  -- bayi (FurnAI dealer_customers ile aynı ilişki)
  name             text NOT NULL,
  created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE sites (
  id          text PRIMARY KEY,
  customer_id text NOT NULL REFERENCES customers(id),
  name        text NOT NULL,
  timezone    text NOT NULL DEFAULT 'Europe/Istanbul'
);

CREATE TABLE machines (
  id                 text PRIMARY KEY,
  customer_id        text NOT NULL REFERENCES customers(id),
  site_id            text REFERENCES sites(id),
  kind               text NOT NULL CHECK (kind IN ('router','panel_saw','edge_bander','boring','vision_station','other')),
  manufacturer       text,
  model              text,
  serial_no          text,
  controller_app     text,                      -- Mach3 | Mach4 | SINUMERIK | Syntec | NcStudio ...
  controller_version text,
  commissioned_at    date,
  maintenance_plan   jsonb NOT NULL DEFAULT '{}',   -- {"lubrication_cut_hours": 40, ...}
  created_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX machines_customer ON machines (customer_id);

-- Sürücü, enerji ölçer, kontrolcü... Model/firmware/haberleşme (baud, parite, adres) burada; değişince yeni satır.
CREATE TABLE machine_components (
  id          bigserial PRIMARY KEY,
  machine_id  text NOT NULL REFERENCES machines(id),
  name        text NOT NULL,                   -- spindle_vfd, energy_meter, controller ...
  vendor_model text,
  firmware    text,
  details     jsonb NOT NULL DEFAULT '{}',     -- identity yükünün tamamı
  comm        jsonb NOT NULL DEFAULT '{}',     -- {"protocol":"modbus-rtu","baudrate":9600,"parity":"E","unit":1}
  first_seen  timestamptz NOT NULL DEFAULT now(),
  last_seen   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (machine_id, name, vendor_model, firmware)
);

CREATE TABLE devices (
  id          text PRIMARY KEY,                -- sertifika CN'i
  machine_id  text NOT NULL REFERENCES machines(id),
  kind        text NOT NULL CHECK (kind IN ('edge','vision')),
  cert_sha256 text,
  status      text NOT NULL DEFAULT 'active' CHECK (status IN ('active','revoked')),
  last_seen   timestamptz,
  online      boolean NOT NULL DEFAULT false
);

-- ---------------------------------------------------------------- takımlar
CREATE TABLE tools (                          -- müşteri takım kütüphanesi
  id           bigserial PRIMARY KEY,
  customer_id  text NOT NULL REFERENCES customers(id),
  type         text NOT NULL,                  -- spiral_up, spiral_down, compression, straight, drill, v_bit, ...
  diameter_mm  numeric(6,2) NOT NULL,
  flutes       smallint,
  cutter_material text,                        -- carbide | pcd | hss
  vendor       text,
  sku          text
);

CREATE TABLE machine_tool_slots (             -- makinedeki T no → takım tanımı (sahada eşlenir)
  machine_id  text NOT NULL REFERENCES machines(id),
  tool_no     integer NOT NULL,
  tool_id     bigint NOT NULL REFERENCES tools(id),
  valid_from  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (machine_id, tool_no, valid_from)
);

CREATE TABLE tool_instances (                 -- fiziksel takımın bir ömrü (takıldı → söküldü)
  id             bigserial PRIMARY KEY,
  machine_id     text NOT NULL REFERENCES machines(id),
  tool_no        integer NOT NULL,
  tool_id        bigint REFERENCES tools(id),
  installed_at   timestamptz NOT NULL,
  removed_at     timestamptz,
  removal_reason text CHECK (removal_reason IN ('wear','break','planned','resharpen','unknown')),  -- ETİKET
  cut_length_m   double precision NOT NULL DEFAULT 0,
  cut_time_s     double precision NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX tool_instances_active ON tool_instances (machine_id, tool_no) WHERE removed_at IS NULL;

-- ---------------------------------------------------------------- işler
CREATE TABLE jobs (
  gcode_sha256      text PRIMARY KEY,
  customer_id       text REFERENCES customers(id),
  source            text NOT NULL CHECK (source IN ('furnai','uploaded')),
  furnai_project_id text,
  program_name      text,
  material          text,
  thickness_mm      numeric(6,2),
  manifest          jsonb NOT NULL,
  created_at        timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- zaman serisi
CREATE TABLE telemetry (
  time              timestamptz NOT NULL,
  machine_id        text NOT NULL,
  state             text,
  tool              integer,
  line              integer,
  gcode_sha256      text,
  spindle_rpm       real,
  spindle_power_kw  real,
  spindle_power_kw_max real,
  spindle_current_a real,
  spindle_torque_nm real,
  spindle_load_pct  real,
  meter_power_w     real,
  meter_power_w_max real,
  meter_pf          real,
  meter_energy_kwh  double precision,
  feed_prog         real,
  feed_actual       real,
  feed_override     real,
  vfd_temp_c        real,
  temp_spindle_c    real,
  temp_cabinet_c    real,
  temp_ambient_c    real,
  dc_bus_v          real,
  vib_rms_g         real,
  vib_vrms_mm_s     real,
  vib_hf_g          real,
  vib_1x_g          real,
  extra             jsonb,                     -- kanonik ama sütunu olmayan değerler
  PRIMARY KEY (machine_id, time)
);
SELECT create_hypertable('telemetry', by_range('time', INTERVAL '1 day'));
ALTER TABLE telemetry SET (timescaledb.compress, timescaledb.compress_segmentby = 'machine_id',
                           timescaledb.compress_orderby = 'time DESC');
SELECT add_compression_policy('telemetry', INTERVAL '7 days');
SELECT add_retention_policy('telemetry', INTERVAL '90 days');

CREATE MATERIALIZED VIEW telemetry_1m WITH (timescaledb.continuous) AS
SELECT time_bucket(INTERVAL '1 minute', time) AS bucket, machine_id,
       avg(spindle_power_kw) AS spindle_power_kw, max(spindle_power_kw_max) AS spindle_power_kw_max,
       avg(meter_power_w) AS meter_power_w, max(meter_energy_kwh) AS meter_energy_kwh,
       avg(spindle_rpm) AS spindle_rpm, avg(feed_actual) AS feed_actual, avg(feed_override) AS feed_override,
       max(vfd_temp_c) AS vfd_temp_c, max(temp_spindle_c) AS temp_spindle_c, avg(temp_ambient_c) AS temp_ambient_c,
       avg(vib_vrms_mm_s) AS vib_vrms_mm_s, avg(vib_hf_g) AS vib_hf_g,
       count(*) FILTER (WHERE state = 'CUTTING') AS cutting_s,
       count(*) FILTER (WHERE state IN ('CUTTING','AIR_CUT','SPINDLE_IDLE')) AS spindle_on_s,
       count(*) AS powered_s
FROM telemetry GROUP BY bucket, machine_id WITH NO DATA;
SELECT add_continuous_aggregate_policy('telemetry_1m', start_offset => INTERVAL '2 hours',
                                       end_offset => INTERVAL '1 minute', schedule_interval => INTERVAL '5 minutes');
SELECT add_retention_policy('telemetry_1m', INTERVAL '3 years');

-- Rölanti gücü (devir kovası → W) günlük anlık görüntüsü: rulman/yağlama trendi.
CREATE TABLE idle_power (
  time        timestamptz NOT NULL,
  machine_id  text NOT NULL,
  rpm_bucket  integer NOT NULL,
  watts       real NOT NULL,
  PRIMARY KEY (machine_id, rpm_bucket, time)
);

CREATE TABLE events (
  time        timestamptz NOT NULL,
  machine_id  text NOT NULL,
  device_id   text NOT NULL,
  epoch       text NOT NULL,
  seq         bigint NOT NULL,
  kind        text NOT NULL,
  severity    text NOT NULL DEFAULT 'info',
  data        jsonb NOT NULL,
  PRIMARY KEY (device_id, epoch, seq, time)
);
SELECT create_hypertable('events', by_range('time', INTERVAL '7 days'));
CREATE INDEX events_machine_kind ON events (machine_id, kind, time DESC);

CREATE TABLE raw_windows (                     -- anomali anındaki 60 sn / 10 Hz ham veri
  id         bigserial PRIMARY KEY,
  time       timestamptz NOT NULL,
  machine_id text NOT NULL,
  reason     text NOT NULL,
  rows       jsonb NOT NULL
);

-- ---------------------------------------------------------------- segmentler (veri madenciliğinin asıl birimi)
CREATE TABLE segments (
  id                bigserial PRIMARY KEY,
  device_id         text NOT NULL,
  epoch             text NOT NULL,
  seq               bigint NOT NULL,
  machine_id        text NOT NULL REFERENCES machines(id),
  tool_instance_id  bigint REFERENCES tool_instances(id),
  tool_no           integer,
  gcode_sha256      text,
  program           text,
  started_at        timestamptz NOT NULL,
  ended_at          timestamptz NOT NULL,
  line_from         integer,
  line_to           integer,
  cut_s             real,
  air_s             real,
  path_mm           real,
  energy_j          real,
  net_energy_j      real,
  mean_net_power_w  real,
  power_max_w       real,
  sce_j_per_mm      real,
  expected_s        real,
  time_ratio        real,
  tool_type         text,
  tool_diameter_mm  real,
  material          text,
  thickness_mm      real,
  depth_mm          real,
  spindle_rpm       real,
  feed_prog         real,
  feed_actual       real,
  feed_override     real,
  vib_rms_g         real,
  vib_vrms_mm_s     real,
  vib_1x_g          real,
  vib_hf_g          real,
  temp_spindle_max_c real,
  data              jsonb NOT NULL,
  UNIQUE (device_id, epoch, seq)
);
CREATE INDEX segments_tool_instance ON segments (tool_instance_id, started_at);
CREATE INDEX segments_machine_time ON segments (machine_id, started_at DESC);

-- ---------------------------------------------------------------- analitik çıktıları
CREATE TABLE tool_health (
  tool_instance_id bigint NOT NULL REFERENCES tool_instances(id),
  computed_at      timestamptz NOT NULL DEFAULT now(),
  wear_index       real,               -- 1.0 = taze takım
  feed_override_trend real,
  time_ratio_trend real,
  rul_m            real,               -- kalan kesim yolu (m)
  rul_low_m        real,
  rul_high_m       real,
  points           integer NOT NULL,
  model            text NOT NULL,
  PRIMARY KEY (tool_instance_id, computed_at)
);

CREATE TABLE maintenance_alerts (
  id          bigserial PRIMARY KEY,
  machine_id  text NOT NULL REFERENCES machines(id),
  component   text NOT NULL,           -- spindle_bearing, vfd_cooling, lubrication, vacuum_pump ...
  rule        text NOT NULL,
  severity    text NOT NULL CHECK (severity IN ('info','warning','alarm')),
  opened_at   timestamptz NOT NULL DEFAULT now(),
  closed_at   timestamptz,
  evidence    jsonb NOT NULL
);
CREATE UNIQUE INDEX maintenance_alerts_open ON maintenance_alerts (machine_id, component, rule) WHERE closed_at IS NULL;

CREATE TABLE maintenance_log (               -- insan girişi (etiket): ne yapıldı
  id          bigserial PRIMARY KEY,
  machine_id  text NOT NULL REFERENCES machines(id),
  done_at     timestamptz NOT NULL,
  component   text NOT NULL,
  action      text NOT NULL,
  note        text
);

-- ---------------------------------------------------------------- vision
CREATE TABLE vision_inspections (
  id               text PRIMARY KEY,           -- cihazın ürettiği zaman sıralı kimlik
  time             timestamptz NOT NULL,
  device_id        text NOT NULL,
  machine_id       text NOT NULL REFERENCES machines(id),   -- vision_station
  station          text,
  mode             text NOT NULL,              -- shadow | active
  decision         text NOT NULL CHECK (decision IN ('OK','NOK','REVIEW')),
  reasons          jsonb NOT NULL DEFAULT '[]',
  part_key         text,                       -- QR k= (FurnAI parça kaydı anahtarı)
  part_uid         text,
  expected         jsonb,
  measured         jsonb,
  anomaly_score    real,
  model_version    text,
  elapsed_ms       integer,
  images           jsonb NOT NULL DEFAULT '[]',   -- nesne deposu anahtarları + sha256
  operator_verdict text CHECK (operator_verdict IN ('OK','NOK')),   -- ETİKET
  verdict_by       text,
  verdict_at       timestamptz
);
CREATE INDEX vision_inspections_machine_time ON vision_inspections (machine_id, time DESC);
CREATE INDEX vision_inspections_part ON vision_inspections (part_key);

CREATE TABLE vision_defects (
  id            bigserial PRIMARY KEY,
  inspection_id text NOT NULL REFERENCES vision_inspections(id),
  kind          text NOT NULL,              -- edge_chip, surface, dimension, hole_count, edge_band ...
  data          jsonb NOT NULL,
  label         text                        -- etiketleme aracından gelen doğru sınıf
);
