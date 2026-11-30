#!/usr/bin/env python3
"""Exports the routed board as a 3D model (GLB) for the Blender scene.

The distribution's KiCad 3D library lacks five of the exact packages, so the
export uses the library model with the same body and pin count for each (only
the hidden exposed pad differs). The board file itself is not changed.

    python3 hardware/implant/export_3d.py [out/pcb3d/implant.glb]
"""
import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
SUBST = {
    "QFN-56-1EP_8x8mm_P0.5mm_EP5.6x5.6mm": "QFN-56-1EP_8x8mm_P0.5mm_EP4.5x5.2mm",
    "QFN-48-1EP_7x7mm_P0.5mm_EP5.6x5.6mm": "QFN-48-1EP_7x7mm_P0.5mm_EP5.15x5.15mm",
    "QFN-48-1EP_6x6mm_P0.4mm_EP4.6x4.6mm": "Qorvo_TQFN66-48-1EP_6x6mm_P0.4mm_EP4.2x4.2mm",
    "DFN-8-1EP_3x2mm_P0.5mm_EP1.7x1.4mm": "DFN-8-1EP_3x2mm_P0.5mm_EP1.7x1.6mm",
    "Oscillator_SMD_SiT_PQFN-4Pin_2.5x2.0mm": "Oscillator_SMD_SeikoEpson_SG210-4Pin_2.5x2.0mm",
}


def main():
    out = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "out/pcb3d/implant.glb").resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    pcb = (HERE / "fpgaxon_implant.kicad_pcb").read_text()
    for old, new in SUBST.items():
        pcb = pcb.replace(f"3dshapes/{old}.step", f"3dshapes/{new}.step")
    with tempfile.TemporaryDirectory() as tmp:
        board = pathlib.Path(tmp) / "implant.kicad_pcb"
        board.write_text(pcb)
        r = subprocess.run(["kicad-cli", "pcb", "export", "glb", "-f", "-o", str(out), "--subst-models",
                            "--include-tracks", "--include-pads", "--include-zones", "--include-soldermask",
                            "--user-origin", "0x0mm", str(board)], capture_output=True, text=True)
    missing = [l for l in r.stdout.splitlines() + r.stderr.splitlines() if "Could not add" in l]
    if r.returncode or missing:
        sys.exit("\n".join([r.stdout, r.stderr]))
    print(f"wrote {out.relative_to(pathlib.Path.cwd()) if out.is_relative_to(pathlib.Path.cwd()) else out}")


if __name__ == "__main__":
    main()
