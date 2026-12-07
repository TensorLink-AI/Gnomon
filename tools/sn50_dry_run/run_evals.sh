#!/bin/bash
# Gnomon 1h field evals: waits for the field fetch + choices, then runs gn_eval.py for blocks 0..8,
# at most 2 at a time (OMP 8 each), only with >= 20 GB RAM free; copies each result to /mnt/gn and logs.
cd /root/gn
until grep -q "^DONE" gn/fetch.log && grep -q "^DONE" gn/run.log 2>/dev/null; do sleep 60; done
mkdir -p /mnt/gn
for i in 0 1 2 3 4 5 6 7 8; do
  [ -s gn/eval_$i.json ] && continue
  while [ "$(pgrep -fc 'gn_eval.py')" -ge 2 ] || [ "$(free -g | awk '/Mem:/{print $7}')" -lt 20 ]; do sleep 30; done
  echo "$(date -u +%T) launch $i" >> gn/evals.log
  (OMP_NUM_THREADS=8 MKL_NUM_THREADS=8 OPENBLAS_NUM_THREADS=8 /root/venv/bin/python -u gn_eval.py $i > gn/eval_$i.log 2>&1;
   cp gn/eval_$i.json gn/eval_$i.log /mnt/gn/ 2>/dev/null; echo "$(date -u +%T) done $i" >> gn/evals.log) &
  sleep 20
done
wait
cp gn/choices.json gn/evals.log /mnt/gn/ 2>/dev/null
echo "$(date -u +%T) ALLDONE" >> gn/evals.log
