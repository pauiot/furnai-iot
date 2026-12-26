"""Mach3 davranış ve güvenlik kurallarını taklit eden sanal CNC sürücüsü."""

from __future__ import annotations

import threading

from pi_agent.cnc_drivers.base import BaseCNCDriver, DriverResult, MachineState
from pi_agent.config import pi_settings


class MockMach3Driver(BaseCNCDriver):
    """Gerçek Mach3 durum makinesi ve güvenlik kurallarını Raspberry Pi tarafında simüle eder."""

    def __init__(
        self,
        safe_z_mm: float | None = None,
        max_single_move_mm: float | None = None,
        min_single_move_mm: float | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self.safe_z = pi_settings.safe_z_mm if safe_z_mm is None else safe_z_mm
        self.max_single_move_mm = (
            pi_settings.max_single_move_mm if max_single_move_mm is None else max_single_move_mm
        )
        self.min_single_move_mm = (
            pi_settings.min_single_move_mm if min_single_move_mm is None else min_single_move_mm
        )
        self.work_limits: dict[str, tuple[float, float]] = {
            "X": (-300.0, 300.0),
            "Y": (-300.0, 300.0),
            "Z": (-100.0, 100.0),
        }
        self.state: MachineState = MachineState.IDLE
        self.spindle_on: bool = False
        self.position: dict[str, float] = {"X": 0.0, "Y": 0.0, "Z": 0.0}
        self.last_mach3_command: str | None = None

    def _snapshot(self) -> dict:
        return {
            "durum": self.state.value,
            "spindle_acik": self.spindle_on,
            "konum": dict(self.position),
            "safe_z_mm": self.safe_z,
            "calisma_limitleri": {k: list(v) for k, v in self.work_limits.items()},
            "son_mach3_komutu": self.last_mach3_command,
        }

    def _result(
        self,
        *,
        success: bool,
        durum: str,
        komutlar: list[str],
        yanit: str,
        onceki: MachineState,
    ) -> DriverResult:
        if komutlar:
            self.last_mach3_command = " | ".join(komutlar)
        return DriverResult(
            success=success,
            durum=durum,
            mach3_komutlari=komutlar,
            cnc_yaniti=yanit,
            onceki_durum=onceki.value,
            sonraki_durum=self.state.value,
            spindle_acik=self.spindle_on,
            konum=dict(self.position),
        )

    def _estop_rejected(self, onceki: MachineState) -> DriverResult:
        return self._result(
            success=False,
            durum="REDDEDILDI_DURUM",
            komutlar=[],
            yanit="Makine Acil Durdurma (E-Stop) modunda. Önce Reset kaldırılmalı.",
            onceki=onceki,
        )

    def get_status(self) -> dict:
        with self._lock:
            return self._snapshot()

    def start(self) -> DriverResult:
        with self._lock:
            onceki = self.state
            if self.state == MachineState.ESTOP:
                return self._estop_rejected(onceki)
            if self.state == MachineState.RUN:
                return self._result(
                    success=False,
                    durum="REDDEDILDI_DURUM",
                    komutlar=[],
                    yanit="Makine zaten çalışıyor (RUN).",
                    onceki=onceki,
                )
            self.state = MachineState.RUN
            self.spindle_on = True
            return self._result(
                success=True,
                durum="UYGULANDI",
                komutlar=["OEM_1000 (Cycle Start)"],
                yanit="Makine başlatıldı (RUN).",
                onceki=onceki,
            )

    def feed_hold(self) -> DriverResult:
        with self._lock:
            onceki = self.state
            if self.state == MachineState.ESTOP:
                return self._estop_rejected(onceki)
            if self.state != MachineState.RUN:
                return self._result(
                    success=False,
                    durum="REDDEDILDI_DURUM",
                    komutlar=[],
                    yanit=f"Beklemeye alma sadece RUN durumunda geçerlidir (Mevcut: {self.state.value}).",
                    onceki=onceki,
                )
            self.state = MachineState.HOLD
            return self._result(
                success=True,
                durum="UYGULANDI",
                komutlar=["OEM_1001 (Feed Hold)"],
                yanit="Makine beklemeye alındı (HOLD).",
                onceki=onceki,
            )

    def resume(self) -> DriverResult:
        with self._lock:
            onceki = self.state
            if self.state == MachineState.ESTOP:
                return self._estop_rejected(onceki)
            if self.state != MachineState.HOLD:
                return self._result(
                    success=False,
                    durum="REDDEDILDI_DURUM",
                    komutlar=[],
                    yanit=f"Devam etme sadece HOLD durumunda geçerlidir (Mevcut: {self.state.value}).",
                    onceki=onceki,
                )
            self.state = MachineState.RUN
            return self._result(
                success=True,
                durum="UYGULANDI",
                komutlar=["OEM_1000 (Cycle Start - Resume)"],
                yanit="Makine kaldığı yerden devam ediyor (RUN).",
                onceki=onceki,
            )

    def stop(self) -> DriverResult:
        with self._lock:
            onceki = self.state
            if self.state == MachineState.ESTOP:
                self.spindle_on = False
                return self._result(
                    success=True,
                    durum="UYGULANDI",
                    komutlar=["OEM_1003 (Stop)", "M5 (Spindle Off)"],
                    yanit="Makine zaten E-Stop modunda; spindle kapalı tutuldu.",
                    onceki=onceki,
                )
            if self.state == MachineState.RUN:
                komutlar = [
                    "OEM_1001 (Feed Hold - Yavaşlat)",
                    "WAIT_STOP",
                    "OEM_1003 (Stop)",
                    "M5 (Spindle Off)",
                ]
            else:
                komutlar = ["OEM_1003 (Stop)", "M5 (Spindle Off)"]
            self.state = MachineState.IDLE
            self.spindle_on = False
            return self._result(
                success=True,
                durum="UYGULANDI",
                komutlar=komutlar,
                yanit="Makine güvenli şekilde durduruldu (IDLE).",
                onceki=onceki,
            )

    def raise_to_safe_z(self) -> DriverResult:
        with self._lock:
            onceki = self.state
            if self.state == MachineState.ESTOP:
                return self._estop_rejected(onceki)
            komutlar: list[str] = []
            if self.state == MachineState.RUN:
                komutlar.append("OEM_1001 (Feed Hold - Z Kaldırma Öncesi)")
                self.state = MachineState.HOLD
            komutlar.append(f"G53 G0 Z{self.safe_z:.1f} (Safe Z)")
            self.position["Z"] = round(self.safe_z, 3)
            return self._result(
                success=True,
                durum="UYGULANDI",
                komutlar=komutlar,
                yanit=f"Spindle/Freze Safe Z ({self.safe_z:.1f} mm) seviyesine kaldırıldı.",
                onceki=onceki,
            )

    def spindle_on_cmd(self) -> DriverResult:
        with self._lock:
            onceki = self.state
            if self.state == MachineState.ESTOP:
                return self._estop_rejected(onceki)
            if self.state == MachineState.RUN:
                return self._result(
                    success=False,
                    durum="REDDEDILDI_DURUM",
                    komutlar=[],
                    yanit="Makine aktif kesim modunda (RUN); manuel spindle komutu engellendi.",
                    onceki=onceki,
                )
            self.spindle_on = True
            return self._result(
                success=True,
                durum="UYGULANDI",
                komutlar=["M3 (Spindle CW / OEM_110)"],
                yanit="Spindle motoru açıldı.",
                onceki=onceki,
            )

    def spindle_off_cmd(self) -> DriverResult:
        with self._lock:
            onceki = self.state
            if self.state == MachineState.ESTOP:
                self.spindle_on = False
                return self._result(
                    success=True,
                    durum="UYGULANDI",
                    komutlar=["M5 (Spindle Off)"],
                    yanit="Spindle motoru kapatıldı.",
                    onceki=onceki,
                )
            komutlar: list[str] = []
            if self.state == MachineState.RUN:
                komutlar.append("OEM_1001 (Feed Hold - Güvenlik)")
                self.state = MachineState.HOLD
            komutlar.append("M5 (Spindle Off)")
            self.spindle_on = False
            return self._result(
                success=True,
                durum="UYGULANDI",
                komutlar=komutlar,
                yanit="Spindle motoru kapatıldı.",
                onceki=onceki,
            )

    def go_to_zero(self) -> DriverResult:
        with self._lock:
            onceki = self.state
            if self.state == MachineState.ESTOP:
                return self._estop_rejected(onceki)
            if self.state != MachineState.IDLE:
                return self._result(
                    success=False,
                    durum="REDDEDILDI_DURUM",
                    komutlar=[],
                    yanit=f"Sıfıra git sadece IDLE durumunda çalıştırılabilir (Mevcut: {self.state.value}).",
                    onceki=onceki,
                )
            komutlar: list[str] = []
            if self.position["Z"] < self.safe_z:
                komutlar.append(f"G53 G0 Z{self.safe_z:.1f} (Önce Safe Z)")
                self.position["Z"] = round(self.safe_z, 3)
            komutlar.append("G90 G0 X0.0 Y0.0 (Sıfır Konumu)")
            self.position["X"] = 0.0
            self.position["Y"] = 0.0
            return self._result(
                success=True,
                durum="UYGULANDI",
                komutlar=komutlar,
                yanit=f"Önce Safe Z ({self.position['Z']:.1f} mm) güvenliği alınıp X=0.0, Y=0.0 konumuna gidildi.",
                onceki=onceki,
            )

    def move_axis(self, axis: str, direction: int, distance_mm: float) -> DriverResult:
        with self._lock:
            onceki = self.state
            if self.state == MachineState.ESTOP:
                return self._estop_rejected(onceki)
            if self.state != MachineState.IDLE:
                return self._result(
                    success=False,
                    durum="REDDEDILDI_DURUM",
                    komutlar=[],
                    yanit=f"Eksen hareketi sadece IDLE durumunda izinlidir (Mevcut: {self.state.value}).",
                    onceki=onceki,
                )
            axis_upper = axis.upper()
            if axis_upper not in self.work_limits:
                return self._result(
                    success=False,
                    durum="REDDEDILDI_LIMIT",
                    komutlar=[],
                    yanit=f"Geçersiz eksen: {axis}",
                    onceki=onceki,
                )
            if distance_mm < self.min_single_move_mm or distance_mm > self.max_single_move_mm:
                return self._result(
                    success=False,
                    durum="REDDEDILDI_LIMIT",
                    komutlar=[],
                    yanit=(
                        f"Tek seferlik hareket sınırı aşıldı: {distance_mm:.2f} mm "
                        f"(İzin verilen: {self.min_single_move_mm:.1f} - {self.max_single_move_mm:.1f} mm)."
                    ),
                    onceki=onceki,
                )
            sign = 1 if direction >= 0 else -1
            delta = round(sign * distance_mm, 3)
            target = round(self.position[axis_upper] + delta, 3)
            min_lim, max_lim = self.work_limits[axis_upper]
            if target < min_lim or target > max_lim:
                return self._result(
                    success=False,
                    durum="REDDEDILDI_LIMIT",
                    komutlar=[],
                    yanit=(
                        f"{axis_upper} ekseni çalışma limiti dışında: {target:.2f} mm "
                        f"(Limit: {min_lim:.1f} .. {max_lim:.1f} mm)."
                    ),
                    onceki=onceki,
                )
            self.position[axis_upper] = target
            komutlar = [f"G91 G0 {axis_upper}{delta:+.2f}", "G90"]
            return self._result(
                success=True,
                durum="UYGULANDI",
                komutlar=komutlar,
                yanit=(
                    f"{axis_upper} ekseni {delta:+.2f} mm hareket etti "
                    f"(Yeni Konum: X={self.position['X']:.1f}, Y={self.position['Y']:.1f}, Z={self.position['Z']:.1f})."
                ),
                onceki=onceki,
            )

    def emergency_stop(self) -> DriverResult:
        with self._lock:
            onceki = self.state
            self.state = MachineState.ESTOP
            self.spindle_on = False
            return self._result(
                success=True,
                durum="UYGULANDI",
                komutlar=["OEM_1021 (E-STOP / RESET)", "M5 (Spindle Off)"],
                yanit="ACİL DURDURMA (E-STOP) AKTİF! Tüm hareketler ve spindle kesildi.",
                onceki=onceki,
            )

    def clear_estop(self) -> DriverResult:
        with self._lock:
            onceki = self.state
            if self.state != MachineState.ESTOP:
                return self._result(
                    success=False,
                    durum="REDDEDILDI_DURUM",
                    komutlar=[],
                    yanit=f"Makine E-Stop modunda değil (Mevcut: {self.state.value}).",
                    onceki=onceki,
                )
            self.state = MachineState.IDLE
            return self._result(
                success=True,
                durum="UYGULANDI",
                komutlar=["OEM_1021 (Reset Kaldırıldı)"],
                yanit="E-Stop reseti kaldırıldı. Makine IDLE durumunda.",
                onceki=onceki,
            )

    def reset_simulator(self) -> dict:
        with self._lock:
            self.state = MachineState.IDLE
            self.spindle_on = False
            self.position = {"X": 0.0, "Y": 0.0, "Z": 0.0}
            self.last_mach3_command = None
            return self._snapshot()
