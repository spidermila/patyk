#!/bin/sh
# Example start, same as README "Installation (Docker)". Data dir: $PATYK_DATA (default ./patyk).
DATA="${PATYK_DATA:-$PWD/patyk}"
docker run -d --name patyk -p 8180:5000 --restart=unless-stopped \
  -e PATYK_PASSWORD \
  -v /etc/localtime:/etc/localtime:ro \
  -v "$DATA/config:/backend/config" -v "$DATA/logs:/backend/logs" \
  patyk-app
