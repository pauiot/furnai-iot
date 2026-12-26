"""Raspberry Pi MockMach3Driver ve execute_cnc_command testleri."""

from __future__ import annotations

from pi_agent.agent import execute_cnc_command
from pi_agent.cnc_drivers.mock_mach3 import MockMach3Driver
from shared.protocol import CNCAction, MSG_COMMAND_RESULT


def test_mock_mach3_lifecycle_and_safety():
    drv = MockMach3Driver(safe_z_mm=50.0, max_single_move_mm=100.0, min_single_move_mm=0.1)

    assert drv.get_status()["durum"] == "IDLE"

    # Başlat -> RUN
    r = drv.start()
    assert r.success is True
    assert r.sonraki_durum == "RUN"
    assert r.spindle_acik is True

    # RUN iken hareket reddedilmeli
    assert drv.move_axis("X", 1, 10.0).durum == "REDDEDILDI_DURUM"

    # Beklemeye al -> HOLD -> Devam et -> RUN
    assert drv.feed_hold().sonraki_durum == "HOLD"
    assert drv.resume().sonraki_durum == "RUN"

    # RUN iken Safe Z -> önce Feed Hold sonra Z=50
    r_z = drv.raise_to_safe_z()
    assert r_z.sonraki_durum == "HOLD"
    assert r_z.konum["Z"] == 50.0
    assert any("OEM_1001" in c for c in r_z.mach3_komutlari)

    # Durdur -> IDLE
    r_stop = drv.stop()
    assert r_stop.sonraki_durum == "IDLE"
    assert r_stop.spindle_acik is False

    # Sıfıra git -> önce Safe Z sonra X0 Y0
    assert drv.move_axis("X", 1, 20.0).success is True
    assert drv.move_axis("Z", -1, 50.0).success is True
    assert drv.position["Z"] == 0.0
    r_zero = drv.go_to_zero()
    assert r_zero.success is True
    assert r_zero.konum == {"X": 0.0, "Y": 0.0, "Z": 50.0}
    assert r_zero.mach3_komutlari[0].startswith("G53 G0 Z50.0")

    # Limit aşımı
    assert drv.move_axis("X", 1, 500.0).durum == "REDDEDILDI_LIMIT"

    # E-Stop kilidi
    assert drv.emergency_stop().sonraki_durum == "ESTOP"
    assert drv.start().durum == "REDDEDILDI_DURUM"
    assert drv.clear_estop().sonraki_durum == "IDLE"


def test_execute_cnc_command_dispatcher():
    drv = MockMach3Driver(safe_z_mm=50.0, max_single_move_mm=100.0, min_single_move_mm=0.1)

    res = execute_cnc_command(
        drv,
        {
            "command_id": "cmd-1",
            "action": CNCAction.MOVE_AXIS.value,
            "parametreler": {"eksen": "Y", "yon": "+", "mesafe_mm": 30.0},
        },
    )
    assert res["type"] == MSG_COMMAND_RESULT
    assert res["command_id"] == "cmd-1"
    assert res["success"] is True
    assert res["durum"] == "UYGULANDI"
    assert res["machine"]["konum"]["Y"] == 30.0

    res_status = execute_cnc_command(drv, {"command_id": "cmd-2", "action": CNCAction.GET_STATUS.value})
    assert res_status["mach3_komutlari"] == ["STATUS_QUERY"]
    assert "Y=30.0" in res_status["cnc_yaniti"]

    res_reset = execute_cnc_command(drv, {"command_id": "cmd-3", "action": CNCAction.RESET_SIMULATOR.value})
    assert res_reset["machine"]["konum"] == {"X": 0.0, "Y": 0.0, "Z": 0.0}
