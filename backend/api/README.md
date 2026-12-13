# API

`cadai/api/server.py` serves the JSON API and the engineer page. Contract and examples:
`docs/api-contracts/api.md`.

Start it:

```bash
python -m cadai.cli serve --port 8765
```

It binds `127.0.0.1` only. A non-loopback bind is refused unless `api.allow_remote` and `api.token`
are set, because that changes the exposure of company drawings and is a decision for IT.
