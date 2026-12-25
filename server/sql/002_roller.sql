-- Veritabanı yetkileri. Şifreler burada değil; `furnai-iot` kurulumda atar.
--   iot_uygulama : ingest, API, analitik (veri okur/yazar, tablo yapısını değiştiremez)
--   iot_okur     : bütün IoT verisini okur (Grafana ve kişiler bu gruba bağlanır)
--   iot_gelistirici : okur + yalnız `calisma` şemasında kendi tablosunu açar
CREATE ROLE iot_uygulama LOGIN;
CREATE ROLE iot_okur NOLOGIN;
CREATE ROLE iot_gelistirici NOLOGIN IN ROLE iot_okur;
CREATE ROLE iot_grafana LOGIN IN ROLE iot_okur;
ALTER ROLE iot_grafana SET default_transaction_read_only = on;
ALTER ROLE iot_grafana SET statement_timeout = '30s';

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON DATABASE furnai_iot FROM PUBLIC;
GRANT CONNECT ON DATABASE furnai_iot TO iot_uygulama, iot_okur;
GRANT TEMPORARY ON DATABASE furnai_iot TO iot_uygulama, iot_gelistirici;
GRANT USAGE ON SCHEMA public TO iot_uygulama, iot_okur;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO iot_uygulama;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO iot_uygulama;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO iot_okur;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO iot_uygulama;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO iot_uygulama;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO iot_okur;

CREATE SCHEMA calisma;
GRANT USAGE ON SCHEMA calisma TO iot_okur;
GRANT CREATE ON SCHEMA calisma TO iot_gelistirici;
