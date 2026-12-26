PRAGMA journal_mode = OFF;
PRAGMA synchronous = OFF;

-- Ortak anahtar: ts_ms (UTC epoch milisaniye, INTEGER) + ts_utc (ISO 8601, 'Z').
-- 1 Hz tablolarda satirlar tam saniyeye hizalidir (ts_ms % 1000 = 0).

CREATE TABLE dataset_info (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE nodes (
  node_id TEXT PRIMARY KEY, role TEXT, description TEXT, hostname TEXT, ip_address TEXT, mqtt_topic TEXT, data_origin TEXT);

CREATE TABLE programs (
  program_id TEXT PRIMARY KEY, name TEXT, file_name TEXT, source TEXT, tool_diameter_mm REAL, material TEXT, thickness_mm REAL,
  signature TEXT, est_duration_s INTEGER, volume_cm3 REAL, gcode TEXT);

CREATE TABLE tools (
  tool_id TEXT PRIMARY KEY, description TEXT, diameter_mm REAL, installed_utc TEXT, removed_utc TEXT, cut_volume_cm3 REAL,
  life_cm3_gt REAL, final_wear_gt REAL, removal_reason TEXT, source TEXT);

CREATE TABLE jobs (
  job_id TEXT PRIMARY KEY, part_id TEXT, program_id TEXT REFERENCES programs(program_id), start_utc TEXT, start_ms INTEGER,
  end_utc TEXT, end_ms INTEGER, duration_s INTEGER, status TEXT, tool_id TEXT, tool_wear_start_gt REAL, tool_wear_end_gt REAL,
  feed_override_pct INTEGER, material_density_factor REAL, quality_gt TEXT, defect_gt TEXT, source TEXT, real_meta TEXT);

CREATE TABLE anomaly_events (
  event_id INTEGER PRIMARY KEY, anomaly_type TEXT, category TEXT, start_utc TEXT, start_ms INTEGER, end_utc TEXT, end_ms INTEGER,
  severity REAL, affected_signals TEXT, description TEXT, job_id TEXT, params TEXT);

CREATE TABLE machine_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts_utc TEXT, ts_ms INTEGER, node_id TEXT, event_type TEXT, job_id TEXT, details TEXT);

CREATE TABLE maintenance_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts_utc TEXT, ts_ms INTEGER, action TEXT, performed_by TEXT, note TEXT);

CREATE TABLE controller_telemetry (
  ts_utc TEXT, ts_ms INTEGER, node_id TEXT, seq INTEGER, source TEXT, job_id TEXT, program_id TEXT, state TEXT, gcode_line INTEGER,
  work_x REAL, work_y REAL, work_z REAL, mach_x REAL, mach_y REAL, mach_z REAL,
  vel_x_mm_min REAL, vel_y_mm_min REAL, vel_z_mm_min REAL, vel_cv_mm_min REAL, feed_cmd_mm_min REAL, feed_override_pct INTEGER,
  spindle_cmd_rpm INTEGER, is_moving INTEGER, estop INTEGER);

CREATE TABLE sensor_telemetry (
  ts_utc TEXT, ts_ms INTEGER, node_id TEXT, seq INTEGER, boot_id TEXT, source TEXT,
  spindle_rpm REAL, spindle_power_kw REAL, spindle_load_pct REAL, spindle_current_a REAL, spindle_temp_c REAL, ambient_temp_c REAL,
  vacuum_kpa REAL, machine_power_kw REAL, energy_kwh REAL,
  vib_rms_g REAL, vib_peak_g REAL, vib_crest REAL, vib_kurtosis REAL, vib_band_10_250_g REAL, vib_band_250_750_g REAL,
  vib_band_750_1500_g REAL, vib_band_1500_3200_g REAL, vib_centroid_hz REAL, vib_dom_freq_hz REAL, vib_1x_g REAL, sensor_status TEXT);

CREATE TABLE labels (
  ts_utc TEXT, ts_ms INTEGER, job_id TEXT, program_id TEXT, machine_state TEXT, is_cutting INTEGER, mrr_mm3_s REAL, tool_id TEXT,
  tool_wear REAL, bearing_degradation REAL, is_anomaly INTEGER, anomaly_type TEXT, anomaly_category TEXT, anomaly_event_id INTEGER,
  severity REAL, sensor_row_present INTEGER, data_source TEXT, split TEXT);

CREATE TABLE vibration_snippets (
  snippet_id INTEGER PRIMARY KEY AUTOINCREMENT, ts_utc TEXT, ts_ms INTEGER, node_id TEXT, fs_hz INTEGER, n_samples INTEGER,
  g_per_lsb REAL, axis TEXT, job_id TEXT, is_cutting INTEGER, is_anomaly INTEGER, anomaly_type TEXT, samples_int16_le BLOB);

CREATE TABLE mach3_real_raw (
  ts_utc TEXT, ts_ms INTEGER, source_file TEXT, collector_version TEXT, collector_job_id TEXT, sample_id TEXT, record_type TEXT,
  address TEXT, field_name TEXT, value TEXT, quality TEXT);

CREATE TABLE mach3_real_vbs_log (
  ts_utc TEXT, ts_ms INTEGER, source_file TEXT, local_time TEXT, loaded_program TEXT, work_x REAL, work_y REAL, work_z REAL,
  feed_dro818 REAL, spindle_s_dro817 REAL, moving INTEGER);


CREATE TABLE doc_generator_code (file_name TEXT PRIMARY KEY, code TEXT);
