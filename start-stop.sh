#!/bin/bash

if pgrep -f bible_reader; then
    pkill -f bible_reader
else
    /usr/bin/python3 /home/andrew/bible-reader/bible-reader.py /home/andrew/bible-reader/bible/
fi
