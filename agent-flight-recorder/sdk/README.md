# flight-recorder-sdk

Python instrumentation SDK for the AI Agent Flight Recorder. It has no runtime
dependencies and works with any agent framework or LLM provider.

See [`../docs/sdk.md`](../docs/sdk.md) for the full guide.

```python
from flight_recorder import Recorder

recorder = Recorder(endpoint="http://localhost:8000", api_key="afr_...")

with recorder.run(agent="research-agent", task="Investigate repository"):
    with recorder.tool_call("git_search"):
        results = search_repository()

recorder.shutdown()
```
