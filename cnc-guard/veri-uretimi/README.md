# Veritabanını üreten kod

Veritabanını kullanmak için bu klasör gerekmez. Verinin nasıl üretildiğini görmek veya değiştirmek isteyenler içindir.

| Dosya | Görevi |
|---|---|
| `gcode_sim.py` | G-code'u gerçek hız ve ivme limitleriyle zaman içinde yürütür |
| `programs.py`, `*.txt` | Üretilen 3 program ve atölyenin 3 gerçek G-code dosyası |
| `gen_dataset.py` | İş planı, takım ömrü, arıza takvimi |
| `vibration.py` | Ham titreşim sinyali ve özellikleri |
| `real_data.py` | Gerçek Mach3 kayıtlarını okur |
| `assemble.py` | Hepsini birleştirip SQLite dosyasını yazar (**ana komut**) |
| `schema.sql`, `docs.sql` | Tablolar ve açıklama tabloları |
| `validate.py`, `validate2.py` | Simülasyonu gerçek kayıtla karşılaştırır |
| `baseline.py` | Isolation Forest ile hızlı kontrol |

## Yeniden üretme

```bash
pip install numpy pandas
MACH3_LOG_DIR=/kayitlarin/yolu GIZLI_KULLANICI=kullanici GIZLI_BILGISAYAR=BILGISAYAR-ADI \
  python3 veri-uretimi/assemble.py cnc_digital_twin.sqlite
```

- Yaklaşık 2–3 dakika sürer. Rastgelelik sabittir (`SEED`), aynı girdiyle aynı veri çıkar.
- **Ham Mach3 kayıtları bu depoda yoktur**, çünkü kullanıcı ve bilgisayar adı içerir. Yeniden üretmek için proje sahibinden istenmelidir.
- `GIZLI_...` değişkenleri bu adları veritabanından siler. Boş bırakmayın.
- `BOSCH_DIR` isteğe bağlıdır: [Bosch CNC Machining](https://github.com/boschresearch/CNC_Machining) verisini (CC BY 4.0) ayrı bir dosyaya ekler. Modelde kullanılmaz.
