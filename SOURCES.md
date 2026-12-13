# Sources

Verified while building this repository (13 December 2026). Vendor documentation changes; check the
installed `MicroStationVBA.chm` on your V8i build for the authoritative API.

## MicroStation V8i VBA

| Topic | Source |
|---|---|
| V8i developer documentation and example code | https://bentleysystems.service-now.com/community?id=kb_article_view&sysparm_article=KB0110700 |
| Getting started with Visual Basic (`VBA LOAD`, `VBA RUN`, Project Manager) | https://bentleysystems.service-now.com/community?id=kb_article_view&sysparm_article=KB0109946 |
| Developing code in VBA (`CreateLineElement2`, `ActiveModelReference.AddElement`) | https://bentleysystems.service-now.com/community?id=kb_article&sysparm_article=KB0110097 |
| Command line switches (`-R` read-only, `-S<startup file>`) | https://bentleysystems.service-now.com/community?id=kb_article&sysparm_article=KB0108974 |
| Autosave settings | https://bentleysystems.service-now.com/community?id=kb_article&sysparm_article=KB0108188 |
| `CreateLineElement1` with a vertex array | https://www.la-solutions.org/CONNECT/MVBA/MVBA-Tips.htm |
| `CreateEllipseElement2(Nothing, center, radiusA, radiusB, rotation)` used for circles | https://wiki.igirder.com/index.php/Lines |
| `CreateTextElement1(Nothing, text, origin, matrix)` and `ActiveSettings.TextStyle` | https://wiki.igirder.com/index.php/Text |
| `Levels.Find`, `AddNewLevel`, `ActiveSettings.Level` | https://wiki.igirder.com/index.php/Lines |
| V8i support status (legacy release) | https://bentleysystems.service-now.com/community?id=kb_article_view&sysparm_article=KB0018932 |

## Local models

| Topic | Source |
|---|---|
| Ollama chat API and structured outputs | https://docs.ollama.com/api/chat , https://docs.ollama.com/capabilities/structured-outputs |
| Ollama local-only mode (`disable_ollama_cloud`, `OLLAMA_NO_CLOUD`) | https://docs.ollama.com/faq |

## Demo data licences

| Topic | Source |
|---|---|
| OpenStreetMap copyright and ODbL 1.0 terms | https://www.openstreetmap.org/copyright |
| ezdxf licence (MIT) | https://github.com/mozman/ezdxf/blob/master/LICENSE |

## Formats

| Topic | Source |
|---|---|
| V8 DGN uses a compound-file container (header used only as a sanity check) | https://cadkit.org/docs/reference/formats/dgn/ |

## Not used, but related

* `ZaZuy/microstation-mcp` - a community MCP bridge for V8i using MDL/COM. Useful reference if you
  later want an out-of-process bridge instead of the in-process VBA module.
* Bentley MCP servers - for MicroStation 2026.2 and newer, not V8i.
