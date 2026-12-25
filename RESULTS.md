# Eval results

- Agent mode: **rules** (keyword fallback, no language model)
- Intents file: `intents.json`
- Task success: **38/40** (95%)
- Constraint violations: **0**
- Average tool calls per task: 4.5
- Latency per task: mean 0.09s, max 0.17s
- Tokens: 0 in, 0 out
- Cost: $0.0000

## Failures

- #20 "a dessert under 150": no preview and order. Reply: 'I found nothing that is safe for you and fits those limits. Shall I relax the price or time?'
- #34 "a dessert under 150": no preview and order. Reply: 'I found nothing that is safe for you and fits those limits. Shall I relax the price or time?'
