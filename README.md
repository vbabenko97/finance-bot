# finance-bot

A single-user Telegram bot and local web tracker for recording expenses, transfers and income. The bot runs on AWS Lambda. Both interfaces use the same DynamoDB table.

The repository includes sample accounts and synthetic test transactions. Configure your own accounts in [accounts.py](telegram_bot/config/accounts.py) before deployment. Keep credentials, statements, exports and real account details out of Git.

## What it does

- **Quick-add free-text**: `15 Groceries`, `25 USD Netflix`, `100 UAH coffee @bank_uah_1` — single-message expense entry with auto-categorisation and an inline Undo.
- **Step-by-step `/add`** when you want a guided flow.
- **Tagged transactions**: `#demo2026 #trip` collapses cross-cutting analytics like "all transactions tagged demo2026" via `/search -t`.
- **`/edit n`** for in-place transaction editing (one field per session) with atomic balance reconciliation across accounts.
- **`/transfer <amt> <from> <to>`** records paired ledger entries linked through a `paired_tx_sk` reference; same-currency and cross-currency both handled via the FX cache.
- **`/summary [YYYY-MM]`** — monthly digest: spend, income, net, top categories, top merchants, vs-previous-month delta, projected end-of-month pace.
- **`/budget` + `/set_budget`** per-category monthly limits, EUR-normalised so a mixed-currency ledger still reports cleanly.
- **`/recurring`** templates with monthly / weekly / daily schedules booked automatically on a daily EventBridge cron.
- **Proactive pace alerts**: same cron checks budgeted categories and pings if projected spend will overshoot the limit by more than 10%.
- **`/export [YYYY-MM]`** ships a UTF-8 CSV via Telegram's `sendDocument` (stdlib multipart, no extra deps).
- **`/portfolio`** + **`/balance`** with FX normalisation across UAH, USD, EUR, USDT, USDC, BTC.

## Accounts and reporting

Keep an account in `ACCOUNTS` and add its ID to `ARCHIVED_ACCOUNTS` to close it. Choose an active default for its currency. History, search and exports retain old transactions. New entries and transfers require active accounts. The scheduler skips recurring payments on archived accounts without advancing their dates.

The tracker includes accounts in `ILLIQUID_ACCOUNTS` in net worth but excludes them from available assets. Available assets are shown before debts.

In `/summary` and the tracker, refunds reduce total spending. Category totals and the needs and wants buckets stay gross because a refund has no link to the original purchase. The 50/30/20 shares can therefore add up to more than 100%.

Both `/export` and the transaction snapshot end with `subcategory` and `report_name`. For example, a subscription with service `Example Music` and description `Premium` appears as `Example Music — Premium` in reports. Stored descriptions stay unchanged.

## Architecture

```
Telegram  ──POST──>  API Gateway v2  ──invoke──>  Lambda (Python 3.11)
                                                    │
                                          ┌─────────┴─────────┐
                                          ▼                   ▼
                                    DynamoDB                Telegram API
                                  (single table)           (sendMessage,
                                  PK=USER#<id>              sendDocument,
                                  SK=TX#/BAL#/                etc.)
                                  BUDGET#/RECUR#/
                                  CONV/UPD#/ALERT#/
                                  FX_RATES)

EventBridge cron  ──invoke──>  same Lambda  ──>  scheduler.run_scheduled_tasks
(daily 06:00 UTC)                                  ├─ book due recurring templates
                                                   └─ send pace alerts
```

Single-table DynamoDB. Every entity lives under `PK=USER#<id>` with a typed `SK` prefix; idempotency markers (`UPD#`) prevent transport retries from double-applying balance changes, while DynamoDB `ConditionExpression`s on item state prevent user-driven double-taps. All multi-row mutations (transaction insert, paired transfer, edit with account change, recurring booking) ride a single `TransactWriteItems` so the balances and the transaction record commit atomically or not at all.

## Layout

```
telegram_bot/
├── handler.py           — Lambda entry, routes API Gateway / SNS / EventBridge events
├── bot/
│   ├── commands/        — command handlers and shared dispatcher
│   ├── conversation.py  — multi-step /add and /edit state machines (TTL-bound in DynamoDB)
│   ├── quick_add.py     — free-text parser + tag extraction
│   ├── scheduler.py     — daily cron: recurring bookings + pace alerts
│   ├── formatters.py    — pure Telegram-message renderers
│   └── telegram_api.py  — urllib-only Telegram REST client (incl. multipart sendDocument)
├── storage/
│   ├── models.py        — Transaction / AccountBalance / RecurringTemplate / ConversationState
│   └── dynamodb.py      — all DynamoDB access; transactional add / update / delete / transfer
├── config/
│   ├── accounts.py      — account inventory (generic in this public copy)
│   ├── categories.py    — flat category taxonomy
│   └── merchants.py     — merchant alias canonicalisation for /summary grouping
├── scripts/             — snapshot export, statement reconciliation and deployment checks
├── tests/               — pytest + moto, golden-path and double-execution coverage
└── infra/
    ├── *.tf             — Lambda, API Gateway v2, DynamoDB, IAM, EventBridge, SNS, CloudWatch alarms
    └── scripts/         — deploy.sh / set_webhook.sh / set_commands.sh
```

No pip dependencies in the deployed zip beyond what Lambda's runtime already provides — `boto3` is on the runtime, the Telegram client uses `urllib.request`, multipart upload is built from `email`-less primitives.

## Tests

```bash
python -m pip install -r telegram_bot/requirements-dev.txt ruff==0.15.0
make test     # pytest
make lint     # ruff
make check    # lint, tests and formatting
```

Use Python 3.11 or 3.12. Install Node.js and Chrome or Chromium to run all tracker tests. Tests that require a missing runtime skip automatically.

Tests use `moto` to fake DynamoDB, `unittest.mock.patch` to stub the Telegram client. Notable coverage:

- Idempotency at two layers: transport (callback-id-derived `UPD#` marker) and state (DynamoDB conditional writes).
- Cross-currency `/transfer` math validated against expected minor-unit conversions.
- `/recurring` schedule advancement across short months, year boundaries, missed-cron catch-up (no backfill on resume).
- Pace alert dedup within 24h, cross-currency budget normalisation, edge cases (zero day, zero limit, missing FX).

## Local web tracker

The Ukrainian tracker reads and writes your live DynamoDB table. Configure AWS credentials, `AWS_DEFAULT_REGION` and `DYNAMODB_TABLE_NAME` for your deployment. Run these commands from the repository root in the Python environment used for tests. Replace the example ID with your Telegram user ID.

```bash
export FINANCE_USER_ID=12345
make tracker
```

Open http://127.0.0.1:8791/. The server has no authentication. Keep it on localhost. Opening the page can refresh a missing FX cache. The tracker can use cached rates beyond their 24-hour TTL until DynamoDB deletes them.

For an IAM user with one MFA device, run `make tracker-mfa` and enter the code in the terminal. The temporary credentials stay in the process. Restart the tracker when they expire.

On macOS, install the dependencies in `.venv`, create `config/private/` and save only your numeric Telegram ID in the ignored file `config/private/tracker-user-id`. Double-click `Start Tracker.command` to use MFA and open port 8792. Each port has its own browser queue.

- **Додати** stores transactions and transfers in this browser until you press **Синхронізувати**. New entries made during sync wait for the next batch. If a reply is lost, check history before retrying. Retry the existing row to reuse its ID.
- **Огляд** shows annual and monthly totals. Months without records leave gaps. Select a month or category to see its transactions.
- **Підписки** saves and deletes subscriptions immediately. It never books charges automatically.
- **Історія** filters by date, category, account, type and original amount. Manual search terms stay out of the URL.

## Local snapshot export

With AWS credentials configured and `FINANCE_USER_ID` set to your Telegram user id:

```bash
make sync-finance                       # writes into ignored exports/
make sync-finance OUT_DIR=/path/to/export
python -m telegram_bot.scripts.check_deploy_drift --function-name finance-bot-webhook
```

The exporter reads DynamoDB without changing it and writes transactions, balances,
and cached FX rates to three CSV files. The transaction filename is
`2026_full_latest.csv` for compatibility; it contains all transactions, without a
year filter. Exported files contain private financial data; keep custom output
directories outside version control. The drift checker compares local bot code
with the deployed Lambda without changing AWS resources.

## Reconcile a statement

With the same AWS and Telegram settings, compare a local bank CSV against the ledger. The command reads DynamoDB and prints financial details, including unmatched descriptions. Keep the input and terminal output private.

```bash
python -m telegram_bot.scripts.reconcile_statement exports/statement.csv --account bank_usd_1
```

Use a UTF-8 CSV with a header. Column 1 holds the date in `DD.MM.YYYY` format with optional `HH:MM:SS`, column 2 the description, column 4 the signed amount and column 10 the balance. The column 4 header must include the currency in parentheses, for example `(USD)`. Without `--account`, the script uses the default account for that currency.

The script matches equal amounts up to seven days apart. Check the monthly gaps even if the final gap is zero, since differences can cancel out. Exit codes are 0 for a zero final gap, 1 for a remaining gap and 2 for an input or AWS error.

## Deploy your own

You'll need: AWS account, Terraform ≥ 1.5, a Telegram bot token from BotFather, your Telegram user id.

```bash
cd telegram_bot/infra
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars: set allowed_user_id and aws_region

# Set TELEGRAM_BOT_TOKEN and WEBHOOK_SECRET_TOKEN securely in the environment.
# Use a random string of at least 32 characters for the webhook secret.
./scripts/deploy.sh         # packages Lambda, applies Terraform, writes SSM SecureStrings
./scripts/set_webhook.sh    # registers the webhook with Telegram
./scripts/set_commands.sh   # populates the / autocomplete menu
```

`deploy.sh` requires a clean `telegram_bot/` directory and a commit present on a remote branch unless you set `ALLOW_DIRTY_DEPLOY=1`. It validates the bot token with Telegram before updating SSM. Rotating an existing webhook secret requires `ALLOW_SECRET_ROTATION=1`. Run `make check-deploy` from the repository root to compare the deployed package with local code.

## Design choices worth pointing out

- **Single-table DynamoDB** rather than per-entity tables. Cheap to operate, fits the access patterns (every read is a `Query` by `PK + begins_with(SK, prefix)`), avoids managing GSIs at this scale. See `storage/dynamodb.py`.
- **Minor-unit arithmetic everywhere** with a per-currency `MINOR_UNIT_FACTOR` (2dp for fiat, 8dp for BTC). No floats touch a balance.
- **Telegram callbacks as a tiny RPC**. Inline-button `callback_data` is a short prefix-typed string (`del:TX#…`, `edit:field:amount`, `add:cat:groceries`), so adding a new flow is a one-line addition to a dispatch table.
- **Conversation state lives in the same DynamoDB table** under SK=`CONV` with a 5-minute TTL — no separate session store, no Redis.
- **Movement-mode transactions** (transfers, withdrawals, FX exchanges) are excluded from `/summary` / `/budget` / pace alerts by filter, so the spending picture stays meaningful even with frequent inter-account moves.
- **Paired transfers via `paired_tx_sk`** — each leg holds a back-reference, so deleting one cascades to the other inside a single transactional write.
- **EventBridge daily cron at 06:00 UTC** branches in the Lambda entry **before** webhook validation, since scheduled events have no `headers` and would otherwise 500.

## License

MIT — see [LICENSE](LICENSE).
