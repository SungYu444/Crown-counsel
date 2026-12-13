# Crown Counsel

Agent HQ built on the [Agent Flight Recorder](agent-flight-recorder/): one place to see your agents, talk to them, and (later) orchestrate multi-layer workers.

See [agent-flight-recorder/docs/crown-counsel.md](agent-flight-recorder/docs/crown-counsel.md) for setup, registry, chat, Floor UI, and Hermes/VPS/Cursor connectors.

Run your own copy with your own database password and API keys. Copy [agent-flight-recorder/.env.example](agent-flight-recorder/.env.example) to `.env`. Do not commit `.env`, keys, or `.data/`. The browser key is the login for that deployment; agents use a separate write key.
