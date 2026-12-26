"""Uretilmis ek programlar (FurnAI tarzi). Gercek programlar: Kapak, Kapak (2)1, doner."""


def _hdr(name, job, mat, size, depth, tools):
    s = [f"(FURNAI SHEET 01 - JOB {job})", f"({mat})", "(for generic ISO controller from FurnAI)", "(Material Size)",
         f"(X= {size[0]:.3f}, Y= {size[1]:.3f}, Z= {size[2]:.3f})", f"(Final Cut Depth Z= {depth:.3f})", "()",
         "(Tools used in this file:)"] + [f"({t})" for t in tools] + [
        "(Elle takim degisimi: her takimdan once makine X0 Y0 noktasina gider ve durur)",
        "(Takimi degistir, Z0'i malzeme ustune sifirla, Cycle Start ile devam et)",
        "G00G21G17G90G40G49G80", "G94"]
    return s


def contour(w, h, depth=18.3, step=6.1, f=1500, ramp=69.723):
    """dikdortgen dis kontur, X negatif yonde (Kapak ile ayni yerlesim)."""
    out = ["X0.000Y0.000F1500.0", "G00X0.000Y0.000", "G00Z5.080", "G1Z0.000F1500.0"]
    z = 0.0
    while z > -depth + 1e-6:
        zn = max(-depth, z - step)
        out += [f"G1X0.000Y{ramp:.3f}Z{zn:.3f}F{f:.1f}", f"G1X0.000Y{h:.3f}F{f:.1f}", f"G1X{-w:.3f}Y{h:.3f}",
                f"G1X{-w:.3f}Y0.000", "G1X0.000Y0.000", f"G1X0.000Y{ramp:.3f}"]
        if zn > -depth + 1e-6:
            out += ["G1X0.000Y0.000", f"G1Z{zn:.3f}F{f:.1f}"]
        z = zn
    out += ["G00Z5.080", "G00Z20.320"]
    return out


def groove(x0, x1, y, depth=8.0, step=4.0, width_off=3.143, f=2400):
    out = []
    z = 0.0
    while z > -depth + 1e-6:
        zn = max(-depth, z - step)
        out += [f"G00X{x0:.3f}Y{y:.3f}", "G00Z5.080", f"G1X{x0 - 45.72:.3f}Y{y:.3f}Z{zn:.3f}F600.0",
                f"G1X{x0:.3f}Y{y:.3f}F{f:.1f}", f"G1X{x1:.3f}Y{y:.3f}", f"G1X{x1:.3f}Y{y - width_off:.3f}",
                f"G1X{x0:.3f}Y{y - width_off:.3f}", "G00Z5.080"]
        z = zn
    return out


def helix_hole(cx, cy, d_hole=35.0, tool_d=8.0, depth=12.0, pitch=2.0, f=1200):
    r = (d_hole - tool_d) / 2
    out = [f"G00X{cx + r:.3f}Y{cy:.3f}", "G00Z5.080", f"G1Z0.000F600.0"]
    z = 0.0
    while z > -depth + 1e-6:
        z = max(-depth, z - pitch)
        out.append(f"G3X{cx + r:.3f}Y{cy:.3f}I{-r:.3f}J0.000Z{z:.3f}F{f:.1f}")
    out += [f"G3X{cx + r:.3f}Y{cy:.3f}I{-r:.3f}J0.000", "G00Z5.080"]
    return out


def tool_block(desc):
    return ["G00Z20.320", "M05", "G00X0.000Y0.000", f"M00 (T4 takimini tak - {desc} - Z0 malzeme ustu - Cycle Start)",
            "G00Z20.320", "S18000M03", "G04P2"]


def end():
    return ["G00X0.000Y0.000", "M09", "M05", "M30"]


def raf():
    s = _hdr("Raf", "0867071A", "Yildiz Entegre MDF-Lam 18 mm _ VT 068 Beyaz _3", (612, 312, 18), -18.3,
             ["4 = Duz freze D8 Kontur {8 mm} H4 - Raf kontur"])
    s += tool_block("Duz freze D8 Kontur") + ["(P01-1 Raf 600x300)"] + contour(600, 300) + end()
    return "\r\n".join(s)


def cekmece():
    s = _hdr("Cekmece", "0867080B", "Yildiz Entegre MDF-Lam 18 mm _ VT 068 Beyaz _2", (462, 192, 18), -18.3,
             ["4 = Duz freze D8 Kontur {8 mm} H4 - Kulp kanali ve Kontur"])
    s += tool_block("Duz freze D8 Kontur") + ["(P01-1 Cekmece On Kulp Kanali)"]
    s += groove(-150.0, -300.0, 160.0) + groove(-150.0, -300.0, 154.0)
    s += ["G00Z20.320", "(P01-1 Cekmece On 450x180)"] + contour(450, 180) + end()
    return "\r\n".join(s)


def yan_panel():
    s = _hdr("YanPanel", "0867093C", "Yildiz Entegre MDF-Lam 18 mm _ VT 068 Beyaz _4", (732, 572, 18), -18.3,
             ["4 = Duz freze D8 Kontur {8 mm} H4 - Mentese yuvasi ve Kontur"])
    s += tool_block("Duz freze D8 Kontur") + ["(P01-1 Yan Panel Mentese Yuvalari D35)"]
    for cy in (100.0, 460.0):
        s += helix_hole(-22.5, cy)
    s += ["G00Z20.320", "(P01-1 Yan Panel 720x560)"] + contour(720, 560) + end()
    return "\r\n".join(s)


GENERATED = {"Raf_600x300": raf, "Cekmece_On_450x180": cekmece, "Yan_Panel_720x560": yan_panel}
