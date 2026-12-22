"""Telegram-клиент базы знаний.

- Сразу отвечает «Ищу в документах…» и заменяет это сообщение ответом — ожидание не выглядит зависанием.
- Помнит последние реплики: уточняющие вопросы («а для магистратуры?») понимаются в контексте.
- Ссылки [1], [2] ведут на первоисточник; у источников видна дата, старые документы помечены.
- Кнопки под ответом: оценка (попадает в журнал вопросов админки) и «Показать цитаты».

Запуск: python -m app.bot (нужен TELEGRAM_TOKEN)."""

import asyncio
import html
import logging
import re
from collections import OrderedDict, defaultdict, deque
from datetime import date

import httpx
from aiogram import Bot, Dispatcher, F
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, Message

from app.config import get_settings

settings = get_settings()
dp = Dispatcher()
TG_LIMIT = 4000
HISTORY_TURNS = 3
OLD_DOC_YEARS = 3
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)

_history: dict[int, deque] = defaultdict(lambda: deque(maxlen=HISTORY_TURNS * 2))
_answers: OrderedDict[int, dict] = OrderedDict()  # query_id -> ответ (для кнопки «Показать цитаты»)


def _headers() -> dict:
    return {"X-Api-Key": settings.api_key} if settings.api_key else {}


def _public_url(src: dict) -> str | None:
    url = src.get("url") or ""
    if url.startswith(("http://", "https://")):
        return url
    if url.startswith("upload://") and settings.public_url:
        return f"{settings.public_url.rstrip('/')}/files/{src['document_id']}"
    return None


def _link(url: str | None, text: str) -> str:
    if url:
        return f'<a href="{html.escape(url, quote=True)}">{html.escape(text)}</a>'
    return html.escape(text)


def _source_line(src: dict) -> str:
    title = src.get("title") or "Документ"
    meta = []
    if src.get("doc_number"):
        meta.append(f"№ {src['doc_number']}")
    if src.get("doc_date"):
        d = date.fromisoformat(src["doc_date"])
        meta.append(f"от {d:%d.%m.%Y}")
        if (date.today() - d).days > OLD_DOC_YEARS * 365:
            meta.append(f"документ {d.year} года — проверьте актуальность")
    suffix = f" ({', '.join(meta)})" if meta else ""
    return f"[{src['n']}] {_link(_public_url(src), title)}{html.escape(suffix)}"


def format_answer(data: dict) -> str:
    sources = {s["n"]: s for s in data.get("sources", [])}
    body = html.escape(data.get("answer", ""))
    body = re.sub(r"\[(\d+)\]", lambda m: _link(_public_url(sources.get(int(m.group(1)), {})), f"[{m.group(1)}]"),
                  body)
    cited = {int(n) for n in re.findall(r"\[(\d+)\]", data.get("answer", ""))}
    shown = [s for n, s in sources.items() if n in cited]
    if shown:
        body += "\n\n<b>Источники</b>\n" + "\n".join(_source_line(s) for s in shown)
    if len(body) > TG_LIMIT:  # не режем посреди HTML-тега
        body = body[:TG_LIMIT].rsplit("\n", 1)[0]
    return body


def keyboard(query_id: int | None, has_claims: bool) -> InlineKeyboardMarkup | None:
    if not query_id:
        return None
    row = [InlineKeyboardButton(text="👍", callback_data=f"fb:{query_id}:1"),
           InlineKeyboardButton(text="👎", callback_data=f"fb:{query_id}:-1")]
    if has_claims:
        row.append(InlineKeyboardButton(text="Показать цитаты", callback_data=f"q:{query_id}"))
    return InlineKeyboardMarkup(inline_keyboard=[row])


async def _keep_typing(bot: Bot, chat_id: int, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await bot.send_chat_action(chat_id, "typing")
        except Exception:
            pass
        try:
            await asyncio.wait_for(stop.wait(), timeout=4)
        except asyncio.TimeoutError:
            pass


@dp.message(CommandStart())
async def start(message: Message) -> None:
    await message.answer(
        "Спросите о документах и порядках организации, например:\n"
        "• Как оплатить обучение?\n"
        "• Порядок предоставления рассрочки\n"
        "• Сколько стоит обучение в этом году\n\n"
        "Можно задавать уточняющие вопросы. /reset — начать разговор заново."
    )


@dp.message(Command("reset"))
async def reset(message: Message) -> None:
    _history.pop(message.chat.id, None)
    await message.answer("Контекст разговора очищен.")


@dp.message(F.text)
async def on_question(message: Message) -> None:
    chat_id = message.chat.id
    placeholder = await message.answer("Ищу в документах…")
    stop = asyncio.Event()
    typing = asyncio.create_task(_keep_typing(message.bot, chat_id, stop))
    try:
        async with httpx.AsyncClient(timeout=300) as client:
            r = await client.post(
                f"{settings.api_url}/ask",
                json={"question": message.text, "history": list(_history[chat_id]), "channel": "telegram"},
                headers=_headers(),
            )
            r.raise_for_status()
            data = r.json()
    except httpx.HTTPError:
        logging.exception("api error")
        await placeholder.edit_text("Сервис поиска сейчас недоступен. Попробуйте через пару минут.")
        return
    finally:
        stop.set()
        await typing

    _history[chat_id].append({"role": "user", "content": message.text})
    _history[chat_id].append({"role": "assistant", "content": data.get("answer", "")[:1000]})
    if data.get("query_id"):
        _answers[data["query_id"]] = data
        while len(_answers) > 500:
            _answers.popitem(last=False)
    await placeholder.edit_text(
        format_answer(data), parse_mode=ParseMode.HTML, link_preview_options=NO_PREVIEW,
        reply_markup=keyboard(data.get("query_id"), bool(data.get("claims"))),
    )


@dp.callback_query(F.data.startswith("fb:"))
async def on_feedback(cb: CallbackQuery) -> None:
    _, query_id, value = cb.data.split(":")
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(f"{settings.api_url}/feedback",
                                  json={"query_id": int(query_id), "value": int(value)}, headers=_headers())
            r.raise_for_status()
    except httpx.HTTPError:
        await cb.answer("Не удалось сохранить оценку", show_alert=False)
        return
    await cb.answer("Спасибо! Оценка поможет улучшить ответы.")
    has_claims = bool(_answers.get(int(query_id), {}).get("claims"))
    if cb.message and has_claims:
        await cb.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Показать цитаты", callback_data=f"q:{query_id}")]]))
    elif cb.message:
        await cb.message.edit_reply_markup(reply_markup=None)


@dp.callback_query(F.data.startswith("q:"))
async def on_quotes(cb: CallbackQuery) -> None:
    data = _answers.get(int(cb.data.split(":")[1]))
    if not data or not cb.message:
        await cb.answer("Цитаты уже недоступны — задайте вопрос ещё раз")
        return
    sources = {s["n"]: s for s in data.get("sources", [])}
    lines = ["<b>Цитаты из документов</b>"]
    for c in data.get("claims", []):
        src = sources.get(c["source"], {})
        lines.append(f"\n[{c['source']}] {_link(_public_url(src), src.get('title') or 'Документ')}\n"
                     f"<i>«{html.escape(c['quote'])}»</i>")
    await cb.answer()
    await cb.message.answer("\n".join(lines)[:TG_LIMIT], parse_mode=ParseMode.HTML, link_preview_options=NO_PREVIEW)


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    if not settings.telegram_token:
        raise SystemExit("Укажите TELEGRAM_TOKEN в .env")
    await dp.start_polling(Bot(settings.telegram_token))


if __name__ == "__main__":
    asyncio.run(main())
