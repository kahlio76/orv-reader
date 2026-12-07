#!/bin/zsh
# Overnight audio tagging. Before running: open Spotify and turn on Private Session
# (Spotify menu > Private Session) so these plays don't change your recommendations or Wrapped.
# Keeps the Mac awake, mutes it while listening, and restores the mute setting at the end.
#   soundtrack/overnight.sh                 everything in the queue
#   soundtrack/overnight.sh --until 07:30   stop in the morning
#   soundtrack/overnight.sh --limit 5       quick test
cd "$(dirname "$0")/.."
exec caffeinate -dims .venv-audio/bin/python -m soundtrack.audio run "$@"
