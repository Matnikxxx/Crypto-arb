#!/usr/bin/env bash
# Small-results persistence on the `platform-results` branch (JSON reports only; raw market data never goes here).
#   scripts/results_branch.sh pull            restore results/ from the branch (no-op if the branch does not exist yet)
#   scripts/results_branch.sh push "message"  copy the result files this job changed onto the branch, merging
#                                             status.json and index.json, and push (retries on concurrent pushes)
set -euo pipefail
B=platform-results
WT=$(mktemp -d)
case "${1:-}" in
  pull)
    if git fetch -q --depth=1 origin "$B" 2>/dev/null; then
      git worktree add -q --detach "$WT/rb" FETCH_HEAD
      mkdir -p results
      if [ -d "$WT/rb/results" ]; then cp -a "$WT/rb/results/." results/; fi
      git worktree remove --force "$WT/rb"
      echo "restored results/ from $B"
    else
      echo "branch $B does not exist yet; starting with empty results/"
    fi
    python -m reporting.results mark-pulled ;;
  push)
    msg="${2:-update results}"
    for i in 1 2 3 4 5; do
      rm -rf "$WT/rb"; git worktree prune
      if git fetch -q --depth=1 origin "$B" 2>/dev/null; then
        git worktree add -q --detach "$WT/rb" FETCH_HEAD
      else
        git worktree add -q --detach "$WT/rb" HEAD
        (cd "$WT/rb" && git checkout -q --orphan "$B-new" && git rm -rq --cached . && find . -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} +)
      fi
      mkdir -p "$WT/rb/results"
      python -m reporting.results sync "$WT/rb/results"   # only files this job changed; status/index files merged
      cat > "$WT/rb/README.md" <<'MD'
# platform-results

Machine-written JSON results (connectivity, history coverage, research, backtests, paper-trading state) from manually
started GitHub Actions workflows. Small summaries only; raw market data lives in the Actions cache / artifacts.
MD
      cd "$WT/rb"
      git add -A
      if git -c user.name="github-actions[bot]" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" commit -qm "$msg"; then :; else echo "nothing to commit"; cd - >/dev/null; break; fi
      if git push -q origin "HEAD:refs/heads/$B"; then echo "pushed results to $B"; cd - >/dev/null; git worktree remove --force "$WT/rb"; exit 0; fi
      cd - >/dev/null
      echo "push rejected (concurrent update); retry $i"; sleep $((2 ** i))
    done
    ;;
  *) echo "usage: $0 pull|push [message]"; exit 2 ;;
esac
