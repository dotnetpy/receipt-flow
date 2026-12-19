"""Azure Functions app (Python v2 model): a thin host layer over ``receipt_flow``.

* ``telegram_webhook`` (HTTP POST): authenticates and stores each update, answering fast.
* ``daily_run`` (timer): processes everything pending and sends the daily report.

All logic lives in the ``receipt_flow`` package; this file only adapts the host's
request/timer objects and builds dependencies once per worker.
"""

import logging
from functools import cache

import azure.functions as func

from receipt_flow.adapters.cosmos import CosmosMessageStore
from receipt_flow.bootstrap import build_message_store, build_processor, http_client
from receipt_flow.config import Settings
from receipt_flow.pipeline.webhook import handle_update

SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"  # noqa: S105 - header name, not a secret

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)


@cache
def _settings() -> Settings:
    return Settings()


@cache
def _message_store() -> CosmosMessageStore:
    # Built once per worker: CosmosClient setup costs a network round trip.
    return build_message_store(_settings())


@app.route(route="telegram/webhook", methods=["POST"])
def telegram_webhook(req: func.HttpRequest) -> func.HttpResponse:
    """Receive a Telegram update (authenticated by the secret token header)."""
    settings = _settings()
    status = handle_update(
        req.get_body(),
        req.headers.get(SECRET_HEADER),
        expected_secret=settings.telegram_webhook_secret.get_secret_value(),
        invoices_chat_id=settings.telegram_invoices_chat_id,
        errors_chat_id=settings.telegram_errors_chat_id,
        store=_message_store(),
    )
    return func.HttpResponse(status_code=int(status))


@app.timer_trigger(schedule="%DAILY_RUN_SCHEDULE%", arg_name="timer", run_on_startup=False)
def daily_run(timer: func.TimerRequest) -> None:
    """Process pending messages once a day (schedule from the app setting)."""
    if timer.past_due:
        logging.warning("daily run is past due; running now")
    with http_client() as client:
        summary = build_processor(_settings(), client).run()
    logging.info(
        "daily run %s: posted=%d errors=%d", summary.run_id, summary.posted, summary.errors
    )
