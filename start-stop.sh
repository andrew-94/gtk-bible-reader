#!/bin/bash

if pgrep -f bible-reader.py; then
    pkill -f bible-reader.py
else
    /home/andrew/bible-reader/bible-reader.py
fi
