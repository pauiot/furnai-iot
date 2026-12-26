"""CNC sürücüleri için ortak soyut temel sınıf ve veri modelleri."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum


class MachineState(str, Enum):
    """Mach3 makine durumları."""

    IDLE = "IDLE"
    RUN = "RUN"
    HOLD = "HOLD"
    ESTOP = "ESTOP"


@dataclass
class DriverResult:
    """Bir CNC komutunun yürütme sonucu."""

    success: bool
    durum: str  # "UYGULANDI" | "REDDEDILDI_DURUM" | "REDDEDILDI_LIMIT"
    mach3_komutlari: list[str]
    cnc_yaniti: str
    onceki_durum: str
    sonraki_durum: str
    spindle_acik: bool
    konum: dict[str, float] = field(default_factory=dict)


class BaseCNCDriver(ABC):
    """Mach3 (Mock / Modbus TCP / Windows COM) sürücüleri için ortak arayüz."""

    @abstractmethod
    def get_status(self) -> dict:
        """Anlık makine durumunu ve koordinatları döndürür."""

    @abstractmethod
    def start(self) -> DriverResult:
        """Makineyi başlatır (Cycle Start)."""

    @abstractmethod
    def stop(self) -> DriverResult:
        """Makineyi güvenli şekilde durdurur."""

    @abstractmethod
    def feed_hold(self) -> DriverResult:
        """Makineyi beklemeye alır (Feed Hold)."""

    @abstractmethod
    def resume(self) -> DriverResult:
        """Beklemedeki makineyi devam ettirir."""

    @abstractmethod
    def raise_to_safe_z(self) -> DriverResult:
        """Frezeyi/Spindle'ı güvenli Z yüksekliğine (Safe Z) kaldırır."""

    @abstractmethod
    def spindle_on_cmd(self) -> DriverResult:
        """Spindle motorunu açar (M3)."""

    @abstractmethod
    def spindle_off_cmd(self) -> DriverResult:
        """Spindle motorunu kapatır (M5)."""

    @abstractmethod
    def go_to_zero(self) -> DriverResult:
        """Önce Safe Z'ye çıkıp iş sıfırına (X0 Y0) gider."""

    @abstractmethod
    def move_axis(self, axis: str, direction: int, distance_mm: float) -> DriverResult:
        """Belirtilen ekseni verilen yön ve mesafede (mm) hareket ettirir."""

    @abstractmethod
    def emergency_stop(self) -> DriverResult:
        """Acil durdurma (E-Stop / Reset) uygular."""

    @abstractmethod
    def clear_estop(self) -> DriverResult:
        """Acil durdurma durumunu temizler ve IDLE durumuna döner."""

    @abstractmethod
    def reset_simulator(self) -> dict:
        """Simülatörü başlangıç durumuna sıfırlar."""
