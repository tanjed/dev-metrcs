# Effort platform, steps 2 to 5

Built without a separate approval round, at the user's request ("continue on the remaining steps, don't wait for my approval"). This records what was decided and by whom. How it works: `README.md` and `AGENT.md`.

## Decided by the user
- Webhooks for PRs and ticket comments, no polling of Azure. Dashboards refresh with the daily sync.
- Freest = no ticket in hand first, then fewest points in hand.
- The AI reviews a PR once, when it becomes ready for review, and comments straight on the lines. The user writes the criteria.
- AI is used for reviewing PRs and for judging human review comments; effort itself comes from ticket points.
- Python, Pydantic AI.

## Decided while building
| Decision | Why | If wrong |
|---|---|---|
| Reviewers come from people active in the repository; everyone if fewer than two | They know the code | Change `Watcher._freest` |
| A ticket without points counts as an average ticket | Otherwise skipping the estimate makes a person look free | `reviewers.py` |
| The message does not show anyone's workload | The channel is public | `build_review_request` |
| Lost webhooks are caught by comparing with the last sync | "So that nothing is missed" | A PR can be announced up to a day late |
| Webhook receiver, AI worker and Azure writer are separate containers or modules; the receiver has no Azure token and the AI worker no write token (all share one database user) | The receiver is on the internet, and the AI reads untrusted text | More containers |
| Findings are shown in Grafana first; posting is a second switch | Lets the team judge quality before developers see comments | One extra setting |
| Points and review effort are not added into one score | No honest exchange rate exists between them | A column in `effort.json` |
| Names go to Grafana only; known names are removed from comments before grading | Privacy | `grading.scrub` |

## Not verified
Mentions through a Teams Workflows webhook, whether publishing a draft sends an event, real webhook deliveries, posting to Azure, and any real AI call.
