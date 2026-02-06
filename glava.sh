#!/usr/bin/env bash

# If running kill
if pgrep -x glava >/dev/null; then
  pkill -x glava
  exit 0
fi

#  start
setsid glava --desktop >/dev/null 2>&1 &

# Wait for wmctrl
until wmctrl -l | grep -i glava >/dev/null; do
  sleep 0.2
done

# Force top
wmctrl -r glava -b add,above

exit 0
