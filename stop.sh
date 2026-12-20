#!/bin/sh
# Stop the tagging run. start.sh resumes where it stopped.
pkill -f "tagger.py full" && echo "Stopped."
