#!/bin/sh
trap 'sleep 1; exit 0' TERM
for _ in $(seq 900); do
  sleep 1
done
