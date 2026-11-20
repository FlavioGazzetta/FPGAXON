#!/bin/sh
# Place, then route with several seeds in parallel (each on its own copy of the
# board) and keep a routing that KiCad's DRC passes: 0 errors, 0 unconnected,
# 0 schematic-parity issues. Among those, the one with the least track and fewest
# bends is kept.
cd "$(dirname "$0")"
python3 gen_pcb.py 2>&1 | grep -E "warning|wrote"
W=$(mktemp -d)
cp fpgaxon_implant.kicad_pro fpgaxon_implant.kicad_sch fpgaxon.kicad_sym sym-lib-table fp-lib-table "$W"/
cp -r fpgaxon.pretty "$W"/
for seed in 0 100 200 300 400 500 600 700; do
  mkdir -p "$W/s$seed"; cp "$W"/*.kicad_* "$W"/*-table "$W/s$seed"/; cp -r "$W/fpgaxon.pretty" "$W/s$seed"/
  cp fpgaxon_implant.kicad_pcb "$W/s$seed"/
  ( PYTHONHASHSEED=0 ROUTE_SEED=$seed ROUTE_PCB="$W/s$seed/fpgaxon_implant.kicad_pcb" python3 gen_route.py > "$W/s$seed/log" 2>&1
    kicad-cli pcb drc --format json --schematic-parity -o "$W/s$seed/drc.json" "$W/s$seed/fpgaxon_implant.kicad_pcb" > /dev/null 2>&1 ) &
done
wait
best=""; bw=99999999
for seed in 0 100 200 300 400 500 600 700; do
  r=$(python3 -c "
import json
d=json.load(open('$W/s$seed/drc.json'))
e=[v for v in d['violations'] if v['severity']=='error']
print(len(e)+len(d['unconnected_items'])+len(d['schematic_parity']), len(e), len(d['unconnected_items']), len(d['violations'])-len(e))" 2>/dev/null || echo "99 x x 99")
  echo "seed $seed: score/errors/unconnected/warnings $r"
  set -- $r
  if [ "$1" = "0" ]; then
    # tidiest clean routing wins: warnings first, then track length (mm) + bends
    q=$(python3 route_stats.py "$W/s$seed/fpgaxon_implant.kicad_pcb" 2>/dev/null | python3 -c "
import re,sys
t=sys.stdin.read(); m=re.search(r'track (\d+) mm.*bends (\d+)',t)
print($4*100000+int(m.group(1))+int(m.group(2)) if m else 99999999)")
    echo "   quality score $q"
    if [ "$q" -lt "$bw" ]; then best=$seed; bw=$q; fi
  fi
done
if [ -n "$best" ]; then
  cp "$W/s$best/fpgaxon_implant.kicad_pcb" fpgaxon_implant.kicad_pcb
  echo "kept seed $best: DRC clean and fully connected"
  rm -rf "$W"; exit 0
fi
echo "no seed was clean (work in $W)"; exit 1
