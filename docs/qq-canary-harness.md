# QQ Canary Harness

Run the non-invasive, real QQ route checks with the project virtual environment:

```powershell
.venv-memory\Scripts\python.exe -m scripts.qq_canary.cli precheck
.venv-memory\Scripts\python.exe -m scripts.qq_canary.cli run --suite route
```

The harness only reads `CANARY_*` environment variables. Its local NapCat peer must listen on loopback, be logged into a test QQ distinct from the server bot QQ, and expose both OneBot HTTP and WebSocket services. It sends from the test QQ to the server bot QQ and receives the response through that local peer.

`artifacts/qq-canary/<run-id>/` contains redacted JSON, Markdown, and relevant incremental log evidence. It never stores the peer token, authorization header, full QQ numbers, raw OneBot frames, or chat history.
