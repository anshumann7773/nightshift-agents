"""Checkout service: the front door. It passes orders on to the payments service."""

import time

import httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from shop.common import PAYMENTS, Log

app = FastAPI()
log = Log("checkout")
http = httpx.AsyncClient(base_url=PAYMENTS, timeout=3)


@app.post("/buy")
async def buy(order: dict):
    start = time.perf_counter()
    try:
        answer = await http.post("/pay", json=order)
        status = 502 if answer.status_code >= 500 else answer.status_code
        text = "payments service failed" if status == 502 else answer.json()["result"]
    except httpx.TimeoutException:
        status, text = 504, "payments service did not answer within 3 s"
    except httpx.HTTPError as error:
        status, text = 502, f"payments service not reachable: {type(error).__name__}"
    level = "error" if status >= 500 else "info"
    log(text, level, order=order["order_id"], status=status, ms=round((time.perf_counter() - start) * 1000))
    return JSONResponse({"result": text}, status)
