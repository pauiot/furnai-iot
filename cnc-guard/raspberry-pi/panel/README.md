# Canlı panel

`server.py` MQTT'yi dinler ve veriyi tarayıcıya aktarır; `index.html` ekranın tamamıdır. Ek paket veya internet gerekmez. Paneli `raspberry-pi/` klasöründen `bash panel.sh` ile başlatın.

## Senaryolar

| Tuş | Senaryo | Ne görülür? |
|---|---|---|
| 1 | Normal üretim | Sağlıklı makine |
| 2 | Takım kırılması | Yük aniden düşer |
| 3 | Vakum arızası | Pompa durur (o gün rulman da bozulmaktadır) |
| 4 | Rulman bozulması | Yavaş ilerleyen arıza ve erken uyarı |
| 5 | Soğutma fanı arızası | Beklenenden fazla ısınma |
| 6 | Gerçek makine kaydı | Atölyeden alınan gerçek hareket, sentetik sensörler |

**Kısayollar:** Boşluk duraklat/devam, sol/sağ ok hız, A arızaya git, F tam ekran.

- **Arızaya git** veriyi atlamaz, hızla akıtır. Dedektör aradaki her saniyeyi işler.
- **Arızanın başlangıç saati** etiketlerden gelir ve yalnızca karşılaştırma için gösterilir. Dedektör etiketleri görmez.
- **"Beklenmeyen ısınma: Bekleniyor"** hata değildir. Isıl model gün ortasında başlatılırsa 2 saatlik veri bekler.

Yeni senaryo eklemek için `server.py` içindeki `SCENARIOS` listesini düzenleyin.
