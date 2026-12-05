#!/bin/sh
cd "$(dirname "$0")/.." && docker compose -p evpn down
