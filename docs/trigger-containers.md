# Firing triggers from a container

To have an agent do something by the clock, you need no container: make a trigger that goes off *Once* or *Repeats* ([Triggers](install.md#triggers)). For the rest, muxtower has no chat bot or plugins of its own, but anything that can send an HTTP request can start work in it: a small container of yours watches or waits, then fires a [trigger](install.md#triggers), and the trigger's action (a task for a session, a new session, a push) does the rest. This page has a complete one, cron in a container; a bot or a watcher sends the same request.

## The request

```
POST /v1/triggers/TRIGGER_ID/fire?key=KEY
X-Muxtower-Trigger-Secret: SECRET
Content-Type: application/json

{"job": "morning", "text": "Time for the morning check"}
```

- **The body** is the event, JSON or plain text, at most 64 KB. The agent gets it as outside data; what to do with it is the trigger's own instruction, written in the app.
- **`?key=`** names the event, so that a retry or a restart does not start the work twice. It counts only when the trigger has *Drop repeats* on, told by *The firing's key*: the same key within the days set there is `deduped`. A firing whose action failed does not use up its key, so it can be sent again.
- **The answer** is 200 with JSON whenever the hub took the event; its `outcome` says what became of it (`delivered`, `started`, `notified`, `deduped`, `rate_limited`, `paused`, `failed`…). The trigger's log in the app shows the same. 404 means a wrong trigger id or a wrong secret (it does not say which).

## Example: cron in a container

It stands for any watcher: a clock is only the shortest one to show.

1. In the app, Triggers › New › *From outside*. Under *More*, turn on *Drop repeats*, told by *The firing's key*, and set *Rate per hour* to a little more than you expect (here, 2). Create it, and copy its secret, shown this once.
2. Put the secret in a file named `trigger_secret` beside the three files below, readable by you alone (`chmod 600 trigger_secret`), and keep it out of git.
3. Put in your trigger's id (it is in the URL of the command the app shows), and run `docker compose up -d --build`.

`compose.yaml`:

```yaml
services:
  morning:
    build: .
    init: true
    restart: unless-stopped
    network_mode: host
    environment:
      MUXTOWER_URL: http://127.0.0.1:8731
      TRIGGER_ID: trg_0123456789ab
    secrets: [trigger_secret]
secrets:
  trigger_secret:
    file: ./trigger_secret
```

`Dockerfile`:

```dockerfile
FROM alpine:3.22
RUN apk add --no-cache curl
COPY fire.sh /usr/local/bin/fire.sh
# 07:00 on weekdays, in UTC. The output goes to the container's log.
RUN chmod +x /usr/local/bin/fire.sh \
 && echo '0 7 * * 1-5 /usr/local/bin/fire.sh >/proc/1/fd/1 2>&1' > /etc/crontabs/root
CMD ["crond", "-f"]
```

`fire.sh`:

```sh
#!/bin/sh
# Fires one muxtower trigger. The date is the key, so a second run on the same day is dropped.
set -eu
key="morning-$(date -u +%F)"
printf 'X-Muxtower-Trigger-Secret: %s\n' "$(cat /run/secrets/trigger_secret)" |
  curl --silent --show-error --fail-with-body --max-time 75 \
    -X POST "$MUXTOWER_URL/v1/triggers/$TRIGGER_ID/fire?key=$key" \
    -H @- -H 'Content-Type: application/json' \
    -d '{"job": "morning", "text": "Time for the morning check"}'
echo
```

Try it without waiting for the clock: `docker compose exec morning fire.sh` prints the hub's answer. Run it twice and the second says `deduped`; a wrong secret or id fails with 404. The scheduled runs print theirs in `docker compose logs`.

## Reaching the hub

Triggers are kept on the hub: fire them there, not at a node (its answer is 404).

- **On the hub's own machine: host networking**, as above. muxtower listens on `127.0.0.1:8731`, and inside a container with its own network `127.0.0.1` is the container itself. This is for Docker on Linux. With Docker Desktop (a hub on a Mac), leave out `network_mode: host` and set `MUXTOWER_URL: http://host.docker.internal:8731`: that name reaches the computer's own loopback, so it should work with no host networking and no LAN mode (not tested on Docker Desktop yet). On Linux that name does not help: with `host-gateway` it is Docker's bridge, where muxtower does not listen, so the connection is refused.
- **From another machine, or without host networking: the hub's LAN address**, with [LAN mode](install.md#on-a-trusted-lan) on (`muxtower expose lan`; the running daemon picks it up, no restart). Leave out `network_mode: host` and set `MUXTOWER_URL: http://192.0.2.10:8731`, with your hub's address in place of this made-up one (`muxtower expose` shows it). Use the address itself: on its LAN listeners muxtower answers only to its own addresses and its `.local` name, so a made-up name you give that address in the container (`extra_hosts`) gets 421. It is plain HTTP, so anyone on that network could read the secret. A firewall on the hub must let the container in.
- **At its HTTPS address** (`https://muxtower.example.com`), if you put [a proxy or a tunnel](install.md#your-own-domain-reachable-from-anywhere) in front: this works too, and it is the encrypted way from another machine. A sign-in gate in front (Cloudflare Access, an SSO proxy) stops the request, since the container never signed in: let `POST /v1/triggers/*/fire` through it, which the trigger's secret still guards.

## Keep it safe

- **The secret goes in the header, from a file** (as here) or an environment variable. Never in the URL: `/fire/SECRET` exists for senders that cannot set a header, but it then shows in the logs of any proxy in front (muxtower's own log leaves it out). `fire.sh` hands the header to curl on its input, so it is not in the process list either. If it leaks, rotate it in the app; the old one stops working at once.
- **Set a rate limit** that fits. A new trigger takes 60 events an hour unless you change it; a loop gone wrong then stops there (`rate_limited`) and you get a push. Empty means no limit.
- **The secret fires that one trigger and nothing else.** Give the container no device token, and no muxtower or Docker socket.
