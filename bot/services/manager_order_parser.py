import re
from decimal import Decimal, InvalidOperation


CURRENCY_ALIASES = (
    (re.compile(r"^(?:евро|eur|ев)$", re.I), "eur"),
    (re.compile(r"^(?:наш\s+)?(?:син(?:ий|ие|их)?|синих долларов|usdnew|нов(?:ый|ые)(?: доллар(?:ы|а))?|с|синии)$", re.I), "usdnew"),
    (re.compile(r"^(?:бел(?:ый|ые|ых)?|б|usd|white|стар(?:ый|ые)(?: доллар(?:ы|а))?)$", re.I), "usd"),
    (re.compile(r"^(?:фунт(?:ы|а|ов|е|ам|ами)?|gbp)$", re.I), "gbp"),
    (re.compile(r"^(?:швейцарск(?:ий|ого|ие|их)\s+)?франк(?:и|а|ов|е|ам|ами)?$|^chf$", re.I), "chf"),
    (re.compile(r"^(?:злот(?:ый|ого|ые|ых|ым|ыми)?|pln)$", re.I), "pln"),
    (re.compile(r"^(?:(?:румынск(?:ий|ого|ие|их)\s+)?(?:лей|лея|леи|леев)|ron)$", re.I), "ron"),
    (re.compile(r"^(?:(?:молдавск(?:ий|ого|ие|их)\s+)?(?:лей|лея|леи|леев)|mdl)$", re.I), "mdl"),
    (re.compile(r"^(?:канадск(?:ий|ого|ие|их)\s+доллар(?:ы|а|ов)?|cad)$", re.I), "cad"),
    (re.compile(r"^(?:норвежск(?:ая|ой|ие|их)\s+крон(?:а|ы|у)?|крон(?:а|ы)?|nok)$", re.I), "nok"),
    (re.compile(r"^(?:грн|uah|гривн(?:а|ы))$", re.I), "uah"),
)

LINE_PATTERN = re.compile(
    r"^(?:\d+[).]\s*)?(купить|продать|обмен)\s+"
    r"([0-9][0-9\s]*(?:[.,][0-9]+)?)\s+(.+)$",
    re.I,
)


def normalize_currency(text):
    normalized = (text or "").strip().lower().replace("  ", " ")
    for pattern, code in CURRENCY_ALIASES:
        if pattern.search(normalized):
            return code
    raise ValueError(f"Неизвестная валюта: {text}")


def normalize_amount(text):
    value = re.sub(r"\s", "", text or "")
    if "," in value and "." in value:
        decimal_separator = "," if value.rfind(",") > value.rfind(".") else "."
        thousands_separator = "." if decimal_separator == "," else ","
        value = value.replace(thousands_separator, "")
        value = value.replace(decimal_separator, ".")
    elif "," in value:
        parts = value.split(",")
        value = "".join(parts) if len(parts[-1]) == 3 else ".".join(parts)
    elif "." in value:
        parts = value.split(".")
        value = "".join(parts) if len(parts[-1]) == 3 else ".".join(parts)
    return value


def parse_manager_operations(text):
    operations = []
    previous_action = None
    continuation_pattern = re.compile(
        r"^([0-9][0-9\s]*(?:[.,][0-9]+)?)\s+(.+)$",
        re.I,
    )

    for raw_line in re.split(
        r"[\n;]+|\s+и\s+(?=(?:купить|продать|обмен)\s+)",
        text or "",
        flags=re.I,
    ):
        line = raw_line.strip().lower()
        if not line:
            continue

        match = LINE_PATTERN.match(line)
        if match:
            action, amount_text, remainder = match.groups()
            previous_action = action
        elif previous_action:
            continuation_match = continuation_pattern.match(line)
            if not continuation_match:
                continue
            action = previous_action
            amount_text, remainder = continuation_match.groups()
        else:
            continue
        separators = re.search(r"[*xх]", remainder)
        if not separators:
            continue

        currency_text = remainder[:separators.start()].strip()
        rate_and_suffix = remainder[separators.end():].strip()
        rate_match = re.match(
            r"([0-9]+(?:[.,][0-9]+)?)(?:\s+(.*))?$", rate_and_suffix)
        if not rate_match:
            continue

        rate_text, suffix = rate_match.groups()
        amount_text = normalize_amount(amount_text)
        rate_text = rate_text.replace(",", ".")

        target_text = None
        exchange_match = re.match(
            r"(.+?)\s*/\s*(?:на\s+)?(.+)$", currency_text, re.I)
        if exchange_match:
            source_text, target_text = exchange_match.groups()
        else:
            source_text = currency_text

        try:
            amount = Decimal(amount_text)
            rate = Decimal(rate_text)
        except InvalidOperation as exc:
            raise ValueError("Некорректная сумма или курс") from exc

        if amount <= 0 or rate <= 0:
            raise ValueError("Сумма и курс должны быть больше нуля")

        currency_code = normalize_currency(source_text)
        target_currency_code = normalize_currency(
            target_text) if target_text else None
        order_type = {"купить": "buy", "продать": "sell",
                      "обмен": "exchange"}[action]

        bonus_match = re.search(
            r"(?:^|\D)(10\s*%|10\s*проц(?:ентов|ента)?)(?:\D|$)", suffix or "")
        bonus_percent = "10.00" if bonus_match else "5.00"

        operations.append({
            "order_type": order_type,
            "amount_currency": str(amount),
            "currency_code": currency_code,
            "target_currency_code": target_currency_code,
            "rate": str(rate),
            "bonus_percent": bonus_percent,
            "comment": (suffix or "").strip(),
        })

    return operations
