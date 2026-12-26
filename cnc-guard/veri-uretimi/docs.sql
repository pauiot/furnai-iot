CREATE INDEX ix_ctrl_ts ON controller_telemetry(ts_ms);
CREATE INDEX ix_ctrl_job ON controller_telemetry(job_id);
CREATE INDEX ix_sens_ts ON sensor_telemetry(ts_ms);
CREATE INDEX ix_lab_ts ON labels(ts_ms);
CREATE INDEX ix_lab_job ON labels(job_id);
CREATE INDEX ix_snip_ts ON vibration_snippets(ts_ms);
CREATE INDEX ix_ev_ts ON machine_events(ts_ms);
CREATE INDEX ix_raw_ts ON mach3_real_raw(ts_ms);

-- TinyML egitimi icin hazir birlesik gorunum (1 Hz)
CREATE VIEW v_ml_features AS
SELECT s.ts_utc, s.ts_ms, l.split, l.job_id, l.program_id, l.machine_state, l.is_cutting,
       c.gcode_line, c.feed_cmd_mm_min, c.feed_override_pct, c.spindle_cmd_rpm, c.vel_cv_mm_min, c.work_z,
       s.spindle_rpm, s.spindle_power_kw, s.spindle_load_pct, s.spindle_current_a, s.spindle_temp_c, s.ambient_temp_c,
       s.spindle_temp_c - s.ambient_temp_c AS spindle_temp_rise_c, s.vacuum_kpa, s.machine_power_kw,
       s.vib_rms_g, s.vib_peak_g, s.vib_crest, s.vib_kurtosis, s.vib_band_10_250_g, s.vib_band_250_750_g, s.vib_band_750_1500_g,
       s.vib_band_1500_3200_g, s.vib_centroid_hz, s.vib_dom_freq_hz, s.vib_1x_g, s.sensor_status,
       l.is_anomaly, l.anomaly_type, l.anomaly_category, l.severity, l.tool_wear AS tool_wear_gt, l.bearing_degradation AS bearing_degradation_gt
FROM sensor_telemetry s
JOIN labels l ON l.ts_ms = s.ts_ms
LEFT JOIN controller_telemetry c ON c.ts_ms = s.ts_ms;

-- Sadece kesim saniyeleri (anomali modeli icin en temiz egitim girdisi)
CREATE VIEW v_ml_cutting AS SELECT * FROM v_ml_features WHERE is_cutting = 1 AND sensor_status = 'OK';

CREATE VIEW v_job_summary AS
SELECT j.job_id, j.program_id, p.name AS program_name, j.start_utc, j.duration_s, j.status, j.tool_id, j.tool_wear_end_gt, j.quality_gt, j.defect_gt, j.source,
       (SELECT ROUND(AVG(s.spindle_load_pct),2) FROM sensor_telemetry s JOIN labels l ON l.ts_ms=s.ts_ms WHERE l.job_id=j.job_id AND l.is_cutting=1) AS avg_cut_load_pct,
       (SELECT ROUND(MAX(s.spindle_temp_c),1) FROM sensor_telemetry s WHERE s.ts_ms BETWEEN j.start_ms AND j.end_ms) AS max_spindle_temp_c,
       (SELECT MAX(l.is_anomaly) FROM labels l WHERE l.job_id=j.job_id) AS has_anomaly
FROM jobs j LEFT JOIN programs p ON p.program_id = j.program_id;

CREATE TABLE doc_tables (table_name TEXT PRIMARY KEY, description TEXT, rate TEXT, origin TEXT);
INSERT INTO doc_tables VALUES
('controller_telemetry','Mach3 kontrolcusunden (mach3-pc-01) okunan veri: is, program satiri, konum, hiz, ilerleme, S komutu, durum. 16-27 Kasim simulasyon (G-code zamanlama simulatoru gercek kayitlarla dogrulandi), 28 Kasim gercek kayit.','1 Hz is sirasinda; bos (IDLE) iken 0.2 Hz','sentetik + gercek'),
('sensor_telemetry','Raspberry Pi 5 kenar dugumu (pi5-edge-01): spindle devir/guc/yuk/akim, sicaklik, vakum, toplam guc, enerji sayaci ve titresim ozellikleri (2048 ornek @6400 Hz pencereden hesaplanmis).','controller ile ayni zaman damgalari','tamamen sentetik (fiziksel model)'),
('labels','Saniye basina yer gercegi: kesim var mi, MRR, takim asinmasi, rulman bozulmasi, anomali tipi/kategori, onerilen bolme (train/validation/test). Model GIRDISI olarak kullanilmamali.','1 Hz','sentetik'),
('vibration_snippets','Ham titresim penceresi (int16, little-endian, 2048 ornek, 6400 Hz). g = deger * g_per_lsb. Ham sinyal uzerinde 1D-CNN / autoencoder egitimi icin.','kesimde her isin 120 snde bir + anomali sirasinda 40 snde bir + darbe anlari','sentetik'),
('jobs','Her is (bir plaka): program, baslangic/bitis, durum, takim, kalite sonucu (goruntu isleme ekibi icin parca kimligi part_id).','is basina','sentetik + gercek'),
('programs','G-code programlari. Kapak, Kapak (2)1, doner kullanicinin gercek dosyalari; Raf, Cekmece, Yan Panel FurnAI tarzinda uretildi.','-','gercek + uretilmis'),
('tools','Takim omru: takildigi/cikarildigi an, kesilen hacim, gercek asinma (gt).','-','sentetik'),
('anomaly_events','Enjekte edilen anomali olaylarinin listesi (baslangic/bitis, tip, kategori, etkiledigi sinyaller).','olay basina','sentetik'),
('machine_events','Kontrolcu/operator olaylari: JOB_START, PAUSE_M00, FEED_HOLD, ESTOP, MANUAL_TOOL_CHANGE, gercek kayit baslangic/bitisleri...','olay basina','sentetik + gercek'),
('maintenance_log','Bakim/operator mudahaleleri (takim degisimi, rulman degisimi, fan, conta, pens). Gercek hayatta etiketin geldigi yer burasidir.','olay basina','sentetik'),
('mach3_real_raw','Gercek Mach3 toplayici CSVlerinin ham hali (fast_sample + metadata + state satirlari). Kullanici adi ve bilgisayar adi anonimlestirildi.','~1 Hz','gercek'),
('mach3_real_vbs_log','Ilk VBScript okuma testlerinin loglari (yerel saat UTCye cevrildi).','~1 Hz','gercek'),
('(ayri dosya) ext_bosch_cnc_vibration','Ayri SQLite dosyasinda: Bosch CNC Machining veri seti alt kumesi (CC BY 4.0, Tnani vd. 2022): 3 makine, 70 anormal + 90 normal surec, 2 kHz uc eksen. Zaman ekseni yok; dis dogrulama icin.','2000 Hz','gercek (harici, metal isleme)'),
('nodes','Dugumler: kimlik, rol, MQTT konusu (node guvenligi ekibi icin).','-','dokumantasyon'),
('v_ml_features','sensor + controller + labels birlesik gorunum (TinyML icin baslangic noktasi).','1 Hz','gorunum'),
('v_ml_cutting','v_ml_features icinde yalniz kesim saniyeleri ve sensor_status=OK.','1 Hz','gorunum'),
('v_job_summary','Is bazli ozet (ortalama kesim yuku, max sicaklik, anomali var mi).','is basina','gorunum');

CREATE TABLE doc_assumptions (topic TEXT, assumption TEXT, basis TEXT);
INSERT INTO doc_assumptions VALUES
('Zaman','Tum zaman damgalari UTC. Atolye yerel saati UTC+3. 1 Hz satirlar tam saniyede. Ekipler ts_ms (INTEGER) uzerinden birlestirmeli.','Ekipler arasi ortak anahtar'),
('Takvim','16-27 Kasim 2026 is gunleri, 08:00-17:00 (yerel), molalar 10:00, 12:00-12:45, 15:00. 27 Kasim 15:00 de biter (gercek kesif oturumu). 28 Kasim yalnizca gercek kayit pencereleri.','Gercek kayit tarihleriyle cakismayacak sekilde'),
('Kinematik','X/Y 116.7 mm/s 1500 mm/s2, Z 25 mm/s 700 mm/s2, trapez profil + kose hiz siniri. Gercek 3 Kapak kosusunda zaman olcegi 1.00, medyan 3B konum hatasi 0.95-1.20 mm.','Mach3 profil parametreleri (gercek tarama)'),
('Spindle','6.0 kW anma, 12.5 A, 380 V, 2 kutup (18000 dev/dk = 300 Hz), miknatislanma akimi 3.0 A, verim 0.85. spindle_load_pct = mekanik guc / anma gucu * 100.','Varsayim; VFD etiketi 7.5 kW/380 V'),
('Kesme','P_kesme = kc * MRR, kc = 0.55 J/mm3 (MDF-Lam), plaka yogunlugu N(1, 0.04). MRR, 0.5 mm izgarali yukseklik haritasiyla G-codedan hesaplandi.','Varsayim; ahsap icin metalden cok dusuk ozgul enerji'),
('Takim asinmasi','w = 0.15(1-e^(-u/0.05)) + 0.55u + 0.30u^4, u = kesilen hacim / takim omru (D8: 38-52 bin cm3). kc carpani 1+0.9 w^1.5. Etiket w >= 0.85. Operator 0.84-0.97 arasinda degistirir; T-D8-002 bilerek gec degistirildi.','Tipik 3 asamali asinma egrisi'),
('Titresim','Radyal ivmeolcer 6400 Hz, 2048 ornek, +-8 g, int16. Bilesenler: 1x/2x devir, 2 agizli dis gecis harmonikleri (kesme kuvvetine orantili), asinmada ~1.1 kHz bant enerjisi, rulmanda BPFO=5.6x darbe + 2.6 kHz rezonans, tirlama 880-1020 Hz, eksen hareketi, pompa 48.5 Hz, gurultu.','Ahsap router literaturu: asinma ile tepe frekansi 400->1200 Hz kayar'),
('Sicaklik','Birinci dereceden isil model: C=26 kJ/K, R=0.058 K/W (fan acik), 0.11 K/W (spindle durmus). Fan arizasinda R x2.6. Ortam 12.5-20.5 C gunluk dongu.','Varsayim'),
('Vakum','Parca boyutuna gore -73..-81 kPa, 2.5 s zaman sabiti. Kacakta %55e kadar kayip, pompa termiginde -8 kPa.','Varsayim'),
('Gercek veri','28 Kasim kayitlarinda kontrolcu sutunlari gercek; sensor sutunlari ayni anin simulasyon durumundan (hizalama hatasi ~1 mm) sentetik uretildi. Gercek kosularin baslangici kayit disi kaldigindan durum observed_partial.','mach3_real_raw ile dogrulanabilir'),
('Sinirlar','Sentetik veri gercek makinenin davranisini garanti etmez. Esikler ve model performansi gercek sensor verisiyle yeniden dogrulanmalidir. Bosch seti metal isleme ve farkli makinedir.','Durustluk notu');

CREATE TABLE doc_anomaly_catalog (anomaly_type TEXT PRIMARY KEY, category TEXT, physical_cause TEXT, expected_signature TEXT, tinyml_difficulty TEXT);
INSERT INTO doc_anomaly_catalog VALUES
('tool_worn','degradation','Takim agzi korlesmesi','Ayni programda yuk ve guc artisi, 750-1500 Hz bant enerjisi artisi','orta (yavas, program baglami gerekir)'),
('tool_breakage','failure','Takim kirilmasi','Kesim satirinda yukun bosta seviyesine dusmesi, tek darbe (yuksek kurtosis/peak), 1x artisi','kolay (ani)'),
('spindle_bearing_degradation','degradation','Rulman dis bilezik hasari','1500-3200 Hz bant, kurtosis, centroid artisi; hafif sicaklik ve bosta guc artisi','orta (yavas)'),
('loose_collet_imbalance','mechanical','Gevsek pens/somun','vib_1x_g belirgin artis (devirle orantili)','kolay'),
('chatter','process','Kararsiz kesme (derin paso)','880-1020 Hz kuvvetli tek ton, vib_rms ve 750-1500 Hz artisi','kolay-orta'),
('vacuum_leak','mechanical','Tabla conta kacagi','vacuum_kpa kademeli yukselis (sifira yaklasma), 250-750 Hz ve kurtosis artisi','kolay (vakum sensoru varsa)'),
('vacuum_loss_trip','failure','Vakum pompasi termik','vacuum_kpa ani kayip, darbeler, ardindan ESTOP','kolay'),
('overload_feed_override','process','Operator ilerleme override %160/%200','Yuk ve guc %60-100 artis, kontrolcude feed_override_pct','kolay (baglamli)'),
('overload_wrong_material','process','Yanlis/yogun malzeme','Ayni programda yuk x2, sicaklik artisi; override yok','orta'),
('spindle_cooling_fan_failure','thermal','Spindle fani arizasi','Ayni yukte normalden yuksek spindle_temp_rise','orta (yavas)'),
('sensor_vibration_dropout','sensor_fault','Sensor iletisim hatasi','vib_* NULL, sensor_status=VIB_DROPOUT','kural ile'),
('sensor_temperature_stuck','sensor_fault','Donuk sicaklik sensoru','spindle_temp_c sabit (degisim 0), status OK','orta (yanlis alarm tuzagi)'),
('sensor_emi_spikes','sensor_fault','Kablo EMI','peak/kurtosis sivri, diger bantlar normal','orta (yanlis alarm tuzagi)'),
('edge_node_offline','data_quality','Pi dugumu yeniden basladi','sensor_telemetry satir yok, seq sifirlanir, boot_id degisir','node guvenligi / veri butunlugu');

INSERT INTO dataset_info VALUES ('usage_python', 'import sqlite3, pandas as pd, numpy as np
con = sqlite3.connect("cnc_digital_twin.sqlite")
# 1) TinyML ozellik tablosu (1 Hz)
df = pd.read_sql("SELECT * FROM v_ml_cutting", con)
train = df[(df.split == "train") & (df.is_anomaly == 0)]   # yalniz normal veriyle egit
test = df[df.split == "test"]
# 2) ham titresim penceresi
ts, blob, k = con.execute("SELECT ts_ms, samples_int16_le, g_per_lsb FROM vibration_snippets LIMIT 1").fetchone()
x_g = np.frombuffer(blob, dtype="<i2") * k   # 2048 ornek, 6400 Hz
# 3) diger ekiplerle birlestirme: ts_ms (UTC epoch ms) ortak anahtar
evt = pd.read_sql("SELECT * FROM machine_events WHERE ts_ms BETWEEN ? AND ?", con, params=(ts - 60000, ts + 60000))');
INSERT INTO dataset_info VALUES ('timestamp_convention', 'ts_ms = UTC epoch milisaniye (INTEGER, birlestirme anahtari); ts_utc = ayni anin ISO 8601 metni (Z). Atolye saati UTC+3. 1 Hz tablolarda ts_ms % 1000 = 0. Diger ekipler (goruntu, servis, node guvenligi) kendi kayitlarini ayni kurala gore yazmali; en yakin saniyeye yuvarlayarak (ts_ms/1000)*1000 ile birlestirilebilir.');
INSERT INTO dataset_info VALUES ('splits', 'train: 16-19 Kasim (agirlikli normal, %5 anomali), validation: 20 ve 23 Kasim (%36 anomali), test: 24-28 Kasim (%26 anomali, 28 Kasim gercek kayit pencereleri dahil). Gozetimsiz anomali modeli icin train icinden is_anomaly=0 satirlari kullanin.');
INSERT INTO dataset_info VALUES ('license_note', 'Sentetik veri ve uretici kod proje icin serbestce kullanilabilir. Ayri dosyadaki Bosch verisi CC BY 4.0: kullanirken Tnani vd. (2022) atfi zorunlu.');
