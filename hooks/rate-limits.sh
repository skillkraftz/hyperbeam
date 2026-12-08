#!/bin/bash
# hyperbeam: called from the user's status line script with Claude Code's status JSON on stdin. Merges its rate_limits into
# $XDG_DATA_HOME/hyperbeam/rate-limits.json so the file never goes backwards: inside one resets_at window the HIGHEST used_percentage wins (usage only
# grows in a window), a later resets_at replaces the entry, an older one is ignored. Every Claude session runs the status line, so writers race: one lock, atomic rename.
d="${XDG_DATA_HOME:-$HOME/.local/share}/hyperbeam"
f="$d/rate-limits.json"
mkdir -p "$d" 2>/dev/null || exit 0
new=$(jq -c '{five_hour: .rate_limits.five_hour, seven_day: .rate_limits.seven_day} | select(.five_hour != null or .seven_day != null)' 2>/dev/null)
[ -n "$new" ] || exit 0
exec 9>"$d/.rl.lock"
flock -w 10 9 || exit 0
old=$(jq -c . "$f" 2>/dev/null)
[ -n "$old" ] || old='{}'
tmp="$d/.rl.$$.tmp"
printf '%s\n%s\n' "$old" "$new" | jq -sc '
  def pick(o; n):
    if n == null then o elif o == null then n
    elif (n.resets_at // 0) > ((o.resets_at // 0) + 60) then n
    elif (n.resets_at // 0) < ((o.resets_at // 0) - 60) then o
    else n + {used_percentage: ([(n.used_percentage // 0), (o.used_percentage // 0)] | max)} end;
  .[0] as $o | .[1] as $n
  | {at: now, five_hour: pick($o.five_hour; $n.five_hour), seven_day: pick($o.seven_day; $n.seven_day)}' > "$tmp" 2>/dev/null
[ -s "$tmp" ] && mv "$tmp" "$f" || rm -f "$tmp"
exit 0
