import re
import time
from typing import Any

from app.models import DigitalGoodItem
from app.settings import get_settings
from app.yandex_market_client import YandexMarketClient
from app.approute_client import AppRouteClient, AppRouteApiError
from app.store import Store

POLL_INTERVAL_SECONDS = 120

ACTIVATION_SLIP = (
    "<ol>"
    "<li>Отправьте менеджеру в чат номер заказа из этого письма.</li>"
    "<li>Мы выдадим ваш товар в течение рабочего времени.</li>"
    "</ol>"
    "<p>График работы и выдачи заказов по МСК:</p>"
    "<p>Пн–Пт: с 08:00 до 20:00</p>"
    "<p>Сб–Вс: с 10:00 до 18:00</p>"
)

APPLE_SLIP = (
    "<h3>Как активировать Apple Gift Card</h3>"
    "<ol>"
    "<li>Откройте App Store на iPhone, iPad или Mac.</li>"
    "<li>Перейдите в профиль и выберите «Погасить подарочную карту или код».</li>"
    "<li>Введите полученный код вручную.</li>"
    "<li>Баланс будет зачислен на ваш Apple ID.</li>"
    "</ol>"
    "<p>Если возникли вопросы, напишите в чат продавца.</p>"
    "<p>График работы по МСК: Пн–Пт 08:00–20:00, Сб–Вс 10:00–18:00</p>"
)

AUTO_DELIVERY_SKU_TO_DENOMINATION: dict[str, str] = {}

DENOM_TR: dict[int, str] = {
    10: "0554a36a-99a6-4863-8289-83cdb4a3f009",
    100: "341910a7-6488-4048-a558-0a295dc7965b",
    150: "028c39dc-ecca-4cc1-b849-bcbabb318342",
    200: "35ffc4f3-76f8-4c8f-b778-c983554e3bb3",
    250: "ef7579c9-1fd7-403d-85f4-f17f9e84b433",
    300: "f6c37882-2ee7-4de9-be28-679b6312f985",
    400: "cc6a2168-998e-4091-bd65-896aad2740f0",
    500: "7478beff-9e95-4f04-9dcf-38ecb343e72e",
    600: "cec50e25-3094-40ce-a0a2-8d71ab89643a",
    750: "39dc3572-e5e3-4cf3-8068-13df60e1993f",
    1000: "b829e6fd-be3b-4a9f-b6f6-a08aeef94647",
    1250: "099a9d91-331f-4805-8104-e2ca7c90657d",
    1500: "92fc86db-c373-4e16-b16f-ad11ba36d487",
}

DENOM_US: dict[int, str] = {
    2: "35f61228-ce9c-4c68-989f-63af12b6e5bb",
    3: "2b59c6a5-8b9f-4d53-ac11-5664ea567105",
    4: "a7cf15e9-f3d7-4a90-8c66-b640a26a73e6",
    5: "06e4e395-9d7b-4194-9150-1438864a3663",
    6: "0767b3b4-5998-48e4-bdfc-e5814799f1d5",
    7: "1996635d-0e53-4af8-9ea0-2af2224e2eff",
    8: "41db9015-7aaf-4058-9f38-97b322579fbc",
    9: "83ad79a5-2a54-4b48-a0cc-7aa69d3202f6",
    10: "1d2203e3-c867-40d3-9684-3fb81264f7ef",
    15: "b94d146e-f2de-40b0-b438-43a1b5143757",
    20: "b85aa8ea-7e2d-4bb5-8785-3fe375988913",
    25: "bde829ed-79c6-49ce-9e98-e12b153a3eb3",
}

DENOM_IN: dict[int, str] = {
    100: "7ff32a1f-37d9-4022-b7ea-624a252804b0",
    200: "2d8788fc-b702-4a98-9855-b8a74c9d1779",
    250: "2e6ad507-3e68-4c9a-a568-3518b98a312a",
    500: "925130ec-150b-4b19-8d93-2022e0f5b292",
    1000: "fcbfe543-8db9-4e30-9868-61c10360f0a2",
    1500: "2ed5149e-1acc-4a29-b953-761b540b79b4",
    2000: "2c3f6288-97fe-490a-9105-d9c3a1fc9dee",
    2500: "7a40086f-d3ba-4feb-a550-ad282218a978",
    3000: "6a11cea9-945a-4706-9a0a-241429dca927",
    4000: "ff90adb5-6fcd-4686-ae63-230de360b7c6",
    5000: "ce699f92-1cc3-46d3-967d-9cbe96a838b2",
    7500: "632e3163-574b-4635-a8f5-de9e4a778ef0",
    10000: "48a4162c-c8ed-41de-8bdd-78a1afffbebc",
}

DENOM_PL: dict[int, str] = {
    25: "f3631173-eaf5-4905-840a-f0586ca04a9f",
    50: "fac55582-214c-47c9-aa46-815b939bd1c0",
    100: "b385ffbc-e250-4bba-992c-4aa3a8d7f140",
    150: "561f5fa0-bcd0-4666-801a-c5bd48aff035",
    200: "44c07ed9-2805-433f-ae34-fc65a2ec2f10",
}


def _mask(s: str) -> str:
    if not s:
        return ""
    n = len(s)
    if n <= 8:
        return ("*" * max(0, n - 4)) + s[-4:]
    return s[:4] + ("*" * (n - 8)) + s[-4:]


def _extract_orders(response: dict[str, Any]) -> list[dict[str, Any]]:
    data = response.get("data", response)
    if isinstance(data, list):
        return [order for order in data if isinstance(order, dict)]
    if not isinstance(data, dict):
        return []

    for key in ("orders", "items", "results"):
        value = data.get(key)
        if isinstance(value, list):
            return [order for order in value if isinstance(order, dict)]

    nested_data = data.get("data")
    if isinstance(nested_data, dict):
        return _extract_orders({"data": nested_data})
    if isinstance(nested_data, list):
        return [order for order in nested_data if isinstance(order, dict)]

    if data.get("orderId") or data.get("result") or data.get("vouchers"):
        return [data]
    return []


def _extract_order_id(response: dict[str, Any]) -> str | None:
    for order in _extract_orders(response):
        order_id = order.get("orderId") or order.get("id")
        if order_id:
            return str(order_id)
    data = response.get("data")
    if isinstance(data, dict):
        order_id = data.get("orderId") or data.get("id")
        if order_id:
            return str(order_id)
    return None


def _voucher_value(voucher: Any) -> str | None:
    if isinstance(voucher, str):
        return voucher
    if not isinstance(voucher, dict):
        return None
    for key in ("pin", "code", "value", "voucher", "voucherCode", "serial"):
        value = voucher.get(key)
        if value:
            return str(value)
    return None


def _looks_masked(value: str) -> bool:
    return "*" in value


def _extract_pin(response: dict[str, Any], allow_masked: bool = False) -> tuple[str | None, int]:
    total_vouchers = 0
    for order in _extract_orders(response):
        voucher_sources = []
        result = order.get("result")
        if isinstance(result, dict):
            voucher_sources.append(result.get("vouchers"))
        voucher_sources.append(order.get("vouchers"))

        for vouchers in voucher_sources:
            if not isinstance(vouchers, list):
                continue
            total_vouchers += len(vouchers)
            for voucher in vouchers:
                value = _voucher_value(voucher)
                if value and (allow_masked or not _looks_masked(value)):
                    return value, total_vouchers
    return None, total_vouchers


def _trace_suffix(response: dict[str, Any]) -> str:
    trace_id = response.get("traceId")
    return f" trace {trace_id}" if trace_id else ""


def _log_approute_error(action: str, error: AppRouteApiError) -> None:
    data = error.response_data if isinstance(error.response_data, dict) else {}
    code = data.get("statusCode") or data.get("error_code")
    message = data.get("statusMessage") or data.get("title") or data.get("detail") or error.response_data
    trace_id = data.get("traceId") or data.get("ray_id")
    retry_after = data.get("retry_after")
    parts = [f"AR {action} error http {error.status_code}"]
    if code is not None:
        parts.append(f"code {code}")
    if message:
        parts.append(f"message {message}")
    if trace_id:
        parts.append(f"trace {trace_id}")
    if retry_after:
        parts.append(f"retry_after {retry_after}s")
    print(" ".join(str(part) for part in parts))


def _handle_create_response(store: Store, y_order_id: int, item_id: int, response: dict[str, Any], source: str = "create") -> tuple[str | None, str | None]:
    ap_order_id = _extract_order_id(response)
    found_pin, total_v = _extract_pin(response, allow_masked=False)
    print(
        f"AR {source} status {response.get('status')} code {response.get('statusCode')}"
        f" orderId {ap_order_id} vouchers {total_v}{_trace_suffix(response)}"
    )
    store.set_created(y_order_id, item_id, ap_order_id)
    if found_pin:
        store.set_pin(y_order_id, item_id, found_pin)
        print(f"AR pin extracted from {source} len {len(found_pin)} sample {_mask(found_pin)}")
    return ap_order_id, found_pin


def process_orders(settings, yandex_market_client) -> None:
    store = Store()
    debug_page = yandex_market_client.get_business_orders(
        business_id=settings.yandex_market_business_id,
        campaign_ids=[settings.yandex_market_campaign_id],
        limit=10,
    )
    for order in debug_page.orders:
        print(f"DEBUG order {order.order_id} campaign {order.campaign_id} status {order.status}")

    processing_orders = yandex_market_client.get_processing_orders(
        business_id=settings.yandex_market_business_id,
        campaign_id=settings.yandex_market_campaign_id,
    )
    print(f"Found {len(processing_orders)} processing orders")

    for order in processing_orders:
        digital_items: list[DigitalGoodItem] = []
        for item in order.items:
            item_sku = str(item.get("shopSku") or item.get("offerId") or "")
            codes: list[str] | None = None
            denom = AUTO_DELIVERY_SKU_TO_DENOMINATION.get(item_sku)
            if not denom and item_sku:
                m = re.match(r"APPLE_(US|TR|IN|INR|PL|PLN)_([0-9]+)", item_sku, re.IGNORECASE)
                if m:
                    region = m.group(1).upper()
                    amount = int(m.group(2))
                    if region == "TR":
                        denom = DENOM_TR.get(amount)
                    elif region == "US":
                        denom = DENOM_US.get(amount)
                    elif region in ("IN", "INR"):
                        denom = DENOM_IN.get(amount)
                    elif region in ("PL", "PLN"):
                        denom = DENOM_PL.get(amount)
            print(f"Order {order.order_id} item {item['id']} sku {item_sku} denom {denom}")
            reference_id = f"ym-{order.order_id}-{item['id']}"
            store.ensure_item(order.order_id, item["id"], reference_id)
            st = store.get_item(order.order_id, item["id"]) or {}
            is_manual_delivery = not denom
            if denom and settings.approute_api_url and settings.approute_api_key and not st.get("delivered"):
                approute = AppRouteClient(settings.approute_api_url, settings.approute_api_key, timeout=settings.yandex_market_request_timeout)
                ap_order_id = st.get("approute_order_id")
                pin_in_store = st.get("pin")
                if not ap_order_id and not pin_in_store:
                    print(f"AR create ref {reference_id} denom {denom}")
                    try:
                        create_resp = approute.create_shop_order(reference_id=reference_id, denomination_id=denom, quantity=1)
                    except AppRouteApiError as e:
                        _log_approute_error("create", e)
                    else:
                        ap_order_id, found_pin = _handle_create_response(store, order.order_id, item["id"], create_resp)
                        if found_pin:
                            pin_in_store = found_pin
                if not pin_in_store:
                    use_unhide = time.time() >= max(store.get_next_unhide_allowed(), st.get("next_unhide_at") or 0)
                    try:
                        if ap_order_id:
                            poll = approute.get_order_by_id(order_id=ap_order_id, unhide=use_unhide)
                            orders_probe = _extract_orders(poll)
                            pin_probe, voucher_probe = _extract_pin(poll, allow_masked=False)
                            if not orders_probe and voucher_probe == 0:
                                print("AR poll by orderId returned empty, retry by referenceId")
                                poll = approute.get_order_by_reference(reference_id=reference_id, unhide=use_unhide)
                            elif pin_probe:
                                store.set_pin(order.order_id, item["id"], pin_probe)
                                print(f"AR pin extracted len {len(pin_probe)} sample {_mask(pin_probe)}")
                                pin_in_store = pin_probe
                        else:
                            poll = approute.get_order_by_reference(reference_id=reference_id, unhide=use_unhide)
                    except AppRouteApiError as e:
                        if getattr(e, "status_code", 0) == 429:
                            now = time.time()
                            store.set_next_unhide_allowed(now + 70)
                            store.set_next_unhide(order.order_id, item["id"], now + 70)
                        _log_approute_error("poll", e)
                        poll = None
                    if poll is not None and not pin_in_store:
                        status = str(poll.get("status"))
                        orders_dbg = _extract_orders(poll)
                        if orders_dbg and not ap_order_id:
                            ap_order_id = _extract_order_id(poll) or ap_order_id
                            if ap_order_id:
                                store.set_created(order.order_id, item["id"], ap_order_id)
                        found_pin, total_v = _extract_pin(poll, allow_masked=False)
                        print(
                            f"AR poll status {status} code {poll.get('statusCode')} orders {len(orders_dbg)}"
                            f" vouchers {total_v} unhide {use_unhide}{_trace_suffix(poll)}"
                        )
                        if not found_pin and not orders_dbg and total_v == 0:
                            print("AR poll empty, retry idempotent create by referenceId")
                            try:
                                replay_resp = approute.create_shop_order(reference_id=reference_id, denomination_id=denom, quantity=1)
                            except AppRouteApiError as e:
                                _log_approute_error("create replay", e)
                            else:
                                replay_order_id, found_pin = _handle_create_response(
                                    store,
                                    order.order_id,
                                    item["id"],
                                    replay_resp,
                                    source="create replay",
                                )
                                ap_order_id = replay_order_id or ap_order_id
                                if found_pin:
                                    pin_in_store = found_pin
                        if found_pin and not pin_in_store:
                            store.set_pin(order.order_id, item["id"], found_pin)
                            print(f"AR pin extracted len {len(found_pin)} sample {_mask(found_pin)}")
                            pin_in_store = found_pin
                if pin_in_store:
                    codes = [pin_in_store]
            if codes:
                slip_text = APPLE_SLIP
                print(f"YM payload item {item['id']} codes 1 slip APPLE")
                digital_items.append(
                    DigitalGoodItem(
                        item_id=item["id"],
                        codes=codes,
                        slip=slip_text,
                        activate_till=settings.digital_goods_activate_till,
                    )
                )
            elif is_manual_delivery and not st.get("delivered"):
                print(f"YM payload item {item['id']} manual slip ACTIVATION")
                digital_items.append(
                    DigitalGoodItem(
                        item_id=item["id"],
                        codes=None,
                        slip=ACTIVATION_SLIP,
                        activate_till=settings.digital_goods_activate_till,
                    )
                )
            else:
                print(f"Skip deliver for item {item['id']} waiting for PIN")
        if digital_items:
            success = yandex_market_client.deliver_digital_goods(
                campaign_id=order.campaign_id,
                order_id=order.order_id,
                items=digital_items,
            )
            print(f"YM deliver order {order.order_id} items {len(digital_items)} -> {'OK' if success else 'FAIL'}")
            if success:
                for digital_item in digital_items:
                    store.mark_delivered(order.order_id, digital_item.item_id)
        else:
            print(f"YM deliver skipped for order {order.order_id}: no PIN yet")


def main() -> None:
    settings = get_settings()
    yandex_market_client = YandexMarketClient(
        api_url=settings.yandex_market_api_url,
        token=settings.yandex_market_token,
        timeout=settings.yandex_market_request_timeout,
    )

    while True:
        try:
            process_orders(settings, yandex_market_client)
        except Exception as error:
            print(f"Error: {error}")
        time.sleep(POLL_INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
