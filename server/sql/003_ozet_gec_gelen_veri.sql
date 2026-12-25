-- Bağlantısı saatlerce kesilen cihaz verisini sonradan gönderir. Eski 2 saatlik pencerede bu veri dakikalık özete hiç
-- girmiyordu. Yenileme yalnız değişen dakikaları işler; pencerenin geniş olması yükü artırmaz.
SELECT remove_continuous_aggregate_policy('telemetry_1m');
SELECT add_continuous_aggregate_policy('telemetry_1m', start_offset => INTERVAL '30 days',
                                       end_offset => INTERVAL '1 minute', schedule_interval => INTERVAL '5 minutes');
-- Henüz özetlenmemiş son dakikalar ham veriden okunur; canlı ekran 5 dakika geriden gelmez.
ALTER MATERIALIZED VIEW telemetry_1m SET (timescaledb.materialized_only = false);
