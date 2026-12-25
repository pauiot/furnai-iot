# Raspberry Pi Pico (MicroPython) — konveyör tetik ve flaş zamanlayıcısı.
#
# Girişler (optokuplör çıkışı, aktif düşük):  GP2 foto sensör, GP4 enkoder A, GP5 enkoder B
# Çıkışlar: GP15 → (1k/1k2 bölücü) → kamera XTR (boşta yüksek, tetikte düşük)
#           GP14 → MOSFET kapısı (LED flaş)
# USB seri çıktısı: "TRIG <seq> <us> <hız_mm_s> <parça_seq> <kare_no>"
#
# Yüksek enkoder frekansında (>20 kHz) MicroPython kesmesi yetmez; o durumda sayımı PIO ile yapın.

from machine import Pin
import time

MM_PER_COUNT = 0.2          # enkoder çözünürlüğü (konveyör tamburuna göre ölçün)
OFFSET_MM = 120.0           # sensör ile kamera optik ekseni arası mesafe
STEP_MM = 450.0             # uzun parçada kareler arası ilerleme (görüş alanı − bindirme)
EXPOSURE_US = 300
FLASH_LEAD_US = 20
FLASH_TAIL_US = 20

sensor = Pin(2, Pin.IN, Pin.PULL_UP)
enc_a = Pin(4, Pin.IN, Pin.PULL_UP)
enc_b = Pin(5, Pin.IN, Pin.PULL_UP)
xtr = Pin(15, Pin.OUT, value=1)
flash = Pin(14, Pin.OUT, value=0)

count = 0
part_seq = 0
trigger_seq = 0
parts = []                  # [başlangıç_sayısı, bitiş_sayısı veya None, sonraki_kare_sayısı, kare_no, parça_seq]
last_speed = (time.ticks_us(), 0)


def on_encoder(pin):
    global count
    count += 1 if enc_b.value() else -1


def on_sensor(pin):
    global part_seq
    if sensor.value() == 0:                    # parça ön kenarı (aktif düşük)
        part_seq += 1
        start = count
        parts.append([start, None, start + int(OFFSET_MM / MM_PER_COUNT), 0, part_seq])
    elif parts and parts[-1][1] is None:       # arka kenar
        parts[-1][1] = count


enc_a.irq(trigger=Pin.IRQ_RISING, handler=on_encoder, hard=True)
sensor.irq(trigger=Pin.IRQ_FALLING | Pin.IRQ_RISING, handler=on_sensor)


def fire(part):
    global trigger_seq
    trigger_seq += 1
    flash.value(1)
    time.sleep_us(FLASH_LEAD_US)
    xtr.value(0)                               # darbe genişliği = pozlama
    time.sleep_us(EXPOSURE_US)
    xtr.value(1)
    time.sleep_us(FLASH_TAIL_US)
    flash.value(0)
    print("TRIG", trigger_seq, time.ticks_us(), speed_mm_s(), part[4], part[3])


def speed_mm_s():
    global last_speed
    now, previous = time.ticks_us(), last_speed
    dt = time.ticks_diff(now, previous[0])
    if dt <= 0:
        return 0
    speed = (count - previous[1]) * MM_PER_COUNT * 1_000_000 / dt
    last_speed = (now, count)
    return int(speed)


step_counts = int(STEP_MM / MM_PER_COUNT)
offset_counts = int(OFFSET_MM / MM_PER_COUNT)
while True:
    if parts:
        part = parts[0]
        if count >= part[2]:
            fire(part)
            part[3] += 1
            part[2] += step_counts
        # Parçanın arka kenarı da kamera alanını geçtiyse parça biter.
        if part[1] is not None and part[2] > part[1] + offset_counts + step_counts:
            parts.pop(0)
    time.sleep_us(50)
