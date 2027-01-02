# Teams, MCP and the concierge

[README](../README.md) · [Install](install.md) · [Web app](web-app.md) · [More than one computer](multi-machine.md) · [Teams](teams.md) · [Agents](agents.md) · [Configuration](configuration.md) · [Security](security.md) · [Design](design.md)

Sessions can work as a team. Each has a **role** (a short label of a few words, such as "tech lead" or "g2 worker", set by you or by the agents) with a **note** (what it does, its scope and its rules) and a **project** (worked out once from its git remote or folder, or set). A team is every session of one project, on whichever machine it runs.

- `my_team` tells a session who it is and who works with it: each teammate's role, machine, state, folder and branch, and the tasks it was sent last.
- `send_task` hands work to a teammate: `to` is a role in your project, `role@project` for another project, a session id, or `concierge` for the concierge (whatever you named it; the hub's, from a node). It arrives headed `[muxtower task from <you>]`; while the receiver waits on a prompt it is queued, and every task is kept on record. This is the default way to write to a teammate.
- `send_message` types into a session at once: only to answer the prompt it is stopped on, send a slash command, or pass on your own words. While the session's input box cannot be seen it types nothing, a slash command included, and says so. It arrives headed `[muxtower message from <sender>]`, so no agent's text passes for yours.
- `watch_session` tells the calling session when another one finishes a turn, needs you, or ends. It goes on after a restart of muxtower, until either session ends or `unwatch_session`.
- Triggers: ask a session to watch something ("watch acme/web for releases; when one comes out, read its notes and list what breaks for us"). Triggers are for events from outside muxtower (a mail, a price, a CI webhook, a file appearing), not for agents to hand each other work: that is `send_task`. It calls `create_trigger(name, instruction)`, then writes and runs its own watcher (cron, systemd) that calls `muxtower trigger NAME --data -` when it finds something, with a small JSON object such as `{"id": "v2.0.0", "url": "https://example.com/releases/v2.0.0"}` (the `id` skips a repeat within 7 days). Each event comes back to that session as a task: your instruction, then the event as data (you can aim it at another session or a role in its Edit before approving it). It fires only after you approve it: your devices get a notification that opens the session that made it, which needs you until you answer: a card there shows the trigger to approve, reject or edit (fix its instruction, then approve it). An agent's trigger takes at most 60 events an hour, a session has at most 3 waiting for you at once. `list_triggers` and `change_trigger` (pause, resume, delete) see only the session's own. More: [design.md › Triggers](design.md#triggers).
- Timers: ask a session to do something by the clock ("look at the CI every 10 minutes until it is green", "every morning at 9"). It calls `create_trigger` with `at`, `every` or `daily`; no approval is needed, for it wakes only itself. It hears its instruction at each time, once it is idle, and says `nothing_new` (you hear nothing) or `done` (the timer ends) with `change_trigger`. Without an end it stops after 50 runs or 7 days. One for a teammate, for a new session each time, or that only sends you a push, it can propose: it waits for your approval, which shows where and when it runs and in which permission mode. The concierge sets one for another session when you ask it to, and proposes one for a new session each time once you name the project or folder. You can make your own for any session, change, pause or delete its, and press Run now. More: [design.md › Timers](design.md#timers).
- Triggers by what sessions do: ask a session to act whenever another one finishes, needs you or fails ("whenever the writer finishes, read what it changed"). It calls `create_trigger` with `when_session` (session ids, or `project:<name>` for any session of it) and `on` (`finished`, `needs_owner`, `failed`; finished by default). For itself and by sessions it names, it needs no approval; for any session of a project, or to reach another session, start a new one or only send you a push, it waits for yours. Like its timers it has an end. One that runs a lot without you is slowed or paused, and says so. For one wait, `watch_session` is enough. You can make your own in the app. More: [design.md › Set off by what sessions do](design.md#set-off-by-what-sessions-do).
- When two sessions write in the same git worktree at once, both are told (a mark in the app, a line in `my_team`), so one commit does not take the other's unfinished change along.
- Across machines, all of this goes through the hub, which sees every session; a node without its hub changes no team data.

Agents set this up themselves with MCP; you can set a session's role and project from the app (Team). More: [design.md › Teams](design.md#teams).

## Edit the playbook on the hub

Use the hub's local terminal or a managed session there. Read the exact part first. The JSON gives its text, mode and integer version, even when the last edit cleared the text. Only a part never saved has version 0. The short hash in `my_team` identifies the combined text a session reads and cannot be used to save an edit.

```sh
muxtower playbook get projects/acme/web
# If get returned version 3 and mode add, save the complete edited text.
muxtower playbook put projects/acme/web --base-version 3 --mode add --file rules.md --note "Update review steps"
```

Use `--file -` for UTF-8 on stdin. Every save replaces the entire part. For a project, `add` puts its text after the shared part. With `replace`, the project ignores the shared part even if the project text is empty. **Editing `shared` affects every team that inherits it.** Use `muxtower playbook get shared` and specify `shared` and `--mode add` when saving it.

In MCP, call `get_playbook_part(scope)` and then `write_playbook(scope, text, mode, base_version, note?)`. Pass the integer version you read. If another edit won, read again and reconcile the changes. If the reply was lost, check the current version and history before trying again. The app keeps each version and can restore an earlier one as a new version.

The local CLI credential can name one project explicitly or edit shared. In a managed session the command uses the session's MCP credential and refuses to switch credentials if it is missing or rejected. An ordinary local session can explicitly edit shared or its current registered project. A folder name alone does not qualify. Membership can change with `set_project`, so this check helps prevent accidental edits. Roles and playbook instructions grant no permissions.

These tools require an up-to-date hub listening on loopback. Use a direct loopback connection with a loopback Host. A node, a paired device token or a request with forwarding headers cannot use them. A transparent tunnel or proxy that appears entirely local and presents a valid local credential is indistinguishable from a local caller. Keep those credentials private and configure proxies to include forwarding headers. A process running as your OS user can read the CLI credential. See [Security](security.md).

## Todo

Open **Todo** to review tasks across projects. Set a due date for a push reminder, or choose a session or project role to take the task now or when it falls due. If the session or role is gone when the task falls due, the hub leaves it open and notifies you.

An ordinary session on the hub or a connected node can call `add_todo(text)` through its own muxtower MCP connection. For example, `add_todo("Review the refund flow before launch")` adds one open task to that session's project on the hub. The session supplies only the text. This grants no access to list, read, edit, close, schedule or delegate Todo items. The concierge keeps its separate management tools.

If a running agent cannot see `add_todo` after an upgrade, refresh the client's MCP tool list (`tools/list`) or reconnect its muxtower MCP server. If the client loads tools only at startup, open a new managed session. Check that both the hub and the session's machine have the update.

## MCP

`/v1/mcp` offers muxtower's sessions as MCP tools (list, read, message, approve, deny, interrupt, start, watch) to any MCP client with a device token, e.g. `claude mcp add --transport http muxtower https://<daemon>/v1/mcp --header "Authorization: Bearer <token>"`.

## OpenCode team members

An OpenCode session muxtower starts gets the same team tools (`my_team`, `send_task`, …) through its MCP configuration ([agents.md › OpenCode](agents.md#agents)), and its first prompt as `--prompt`. A teammate can start one with a role and its task:

```
start_session(runtime="opencode", role="reviewer", prompt="Review the launch change on this branch and send_task your findings to the lead.")
```

Install and configure `opencode` on that machine first. muxtower links to the API each OpenCode it starts serves, so it knows when the agent works or waits on a prompt: a task sent to it waits until it is free, and goes to it whole. Read it with `read_session` or its terminal.

## The concierge

With `concierge.enabled` (on by default on a fresh hub where an agent that can host it is signed in; an upgraded install keeps it off until you turn it on), muxtower keeps its own session wired to these tools (Claude Code's, or another agent whose runtime file says it can host it): talk to it (from the glasses, the apps, or Remote Control) and it relays to, reports on and answers for your other sessions. It has muxtower's tools only: no shell, files or web, so to see a file or run something it asks the session that works there.

## The stream

The stream (`/v1/stream`) can send a screen as patches on the one before (`encoding: "lines"`, [design.md › Screens as patches](design.md#screens-as-patches)); a client of your own can ignore that and gets whole screens.
