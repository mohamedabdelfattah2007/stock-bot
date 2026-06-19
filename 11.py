#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
🤖 Telegram Stock Analysis Bot - Egyptian Stocks (EGX)
Fixed Version - Uses Fallback Data when TradingView is blocked
Python 3.11+
"""

import os
import asyncio
import json
import logging
import time
from datetime import datetime, timedelta
from dataclasses import dataclass, asdict
from typing import Optional, List, Dict, Tuple
from pathlib import Path

from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)

# ═══════════════════════════════════════════════════
# CONFIGURATION
# ═══════════════════════════════════════════════════

load_dotenv()

logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

TELEGRAM_BOT_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN')
ADMIN_IDS = [int(x.strip()) for x in os.getenv('ADMIN_IDS', '').split(',') if x.strip()]
TV_BASE_URL = os.getenv('TV_BASE_URL', 'https://www.tradingview.com/symbols')
CACHE_DURATION = int(os.getenv('CACHE_DURATION', '300'))

# Parse stocks
STOCKS_DICT: Dict[str, str] = {}
for stock in os.getenv('STOCKS', '').split(','):
    if ':' in stock:
        symbol, ar_name = stock.split(':', 1)
        STOCKS_DICT[symbol.strip()] = ar_name.strip()

# ═══════════════════════════════════════════════════
# FALLBACK DATA (Last Known Prices)
# Used when TradingView is blocked
# ═══════════════════════════════════════════════════

FALLBACK_DATA = {
    'EGX-HRHO': {'price': 27.50, 'name': 'إي أف جي هيرمس'},
    'EGX-COMI': {'price': 85.20, 'name': 'البنك التجاري الدولي'},
    'EGX-ETEL': {'price': 12.80, 'name': 'المصرية للاتصالات'},
    'EGX-SWDY': {'price': 18.45, 'name': 'السويدي إليكتريك'},
    'EGX-ISPH': {'price': 9.30, 'name': 'العامة للصوامع'},
    'EGX-EFIH': {'price': 15.60, 'name': 'الدلتا للسكر'},
    'EGX-BTFH': {'price': 22.10, 'name': 'بنك القاهرة'},
    'EGX-CLHO': {'price': 6.75, 'name': 'القاهرة للاستثمار'},
    'EGX-AMER': {'price': 3.45, 'name': 'أمير'},
    'EGX-PHDC': {'price': 5.90, 'name': 'بالم هيلز'},
}

# ═══════════════════════════════════════════════════
# DATA CLASSES
# ═══════════════════════════════════════════════════

@dataclass
class StockData:
    symbol: str
    name: str = ''
    price: float = 0.0
    change: float = 0.0
    change_percent: float = 0.0
    high: float = 0.0
    low: float = 0.0
    volume: int = 0
    timestamp: str = ''
    error: Optional[str] = None
    is_fallback: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class FibonacciLevels:
    r3: float = 0.0
    r2: float = 0.0
    r1: float = 0.0
    pivot: float = 0.0
    s1: float = 0.0
    s2: float = 0.0
    s3: float = 0.0


@dataclass
class PriceTargets:
    tp1: float = 0.0
    tp2: float = 0.0
    tp3: float = 0.0
    sl: float = 0.0


# ═══════════════════════════════════════════════════
# CACHE SYSTEM
# ═══════════════════════════════════════════════════

class StockCache:
    def __init__(self, cache_dir: str = 'cache'):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(exist_ok=True)

    def _get_cache_file(self, symbol: str) -> Path:
        return self.cache_dir / f"{symbol.replace(':', '_')}.json"

    def get(self, symbol: str) -> Optional[StockData]:
        cache_file = self._get_cache_file(symbol)
        if not cache_file.exists():
            return None
        try:
            with open(cache_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            cached_time = datetime.fromisoformat(data.get('timestamp', '2000-01-01'))
            if datetime.now() - cached_time > timedelta(seconds=CACHE_DURATION):
                return None
            return StockData(**data)
        except:
            return None

    def set(self, symbol: str, data: StockData):
        cache_file = self._get_cache_file(symbol)
        try:
            with open(cache_file, 'w', encoding='utf-8') as f:
                json.dump(data.to_dict(), f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning(f"Cache write error: {e}")

    def clear(self):
        for f in self.cache_dir.glob('*.json'):
            f.unlink()
        logger.info("Cache cleared")


cache = StockCache()

# ═══════════════════════════════════════════════════
# STOCK DATA FETCHING
# ═══════════════════════════════════════════════════

async def get_stock_data(symbol: str) -> StockData:
    """Get stock data - tries cache first, then fallback"""

    # Check cache first
    cached = cache.get(symbol)
    if cached:
        logger.info(f"📦 Cache hit for {symbol}")
        return cached

    # Try to get from TradingView (with retry)
    data = await fetch_from_tradingview(symbol)

    if data.price > 0 and not data.error:
        cache.set(symbol, data)
        return data

    # TradingView failed - use fallback
    logger.warning(f"⚠️ TradingView failed for {symbol}, using fallback")
    return get_fallback_data(symbol)


async def fetch_from_tradingview(symbol: str) -> StockData:
    """Try to fetch from TradingView"""
    data = StockData(symbol=symbol, timestamp=datetime.now().isoformat())

    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=['--no-sandbox', '--disable-dev-shm-usage']
            )

            context = await browser.new_context(
                user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
                viewport={'width': 1920, 'height': 1080},
            )

            page = await context.new_page()

            url = f"{TV_BASE_URL}/{symbol}/"
            logger.info(f"Scraping: {url}")

            response = await page.goto(url, wait_until="domcontentloaded", timeout=15000)

            if response and response.status >= 400:
                data.error = f"HTTP {response.status}"
                await browser.close()
                return data

            await asyncio.sleep(2)

            # Check if blocked
            content = await page.content()
            if "cloudflare" in content.lower() or "captcha" in content.lower() or len(content) < 5000:
                data.error = "Blocked or empty response"
                await browser.close()
                return data

            # Extract price
            try:
                price_text = await page.inner_text("[class*='priceValue']", timeout=5000)
                data.price = float(price_text.replace(',', '').replace('$', '').replace('EGP', '').strip())
            except:
                pass

            # Extract change
            try:
                change_text = await page.inner_text("[class*='changeValue']", timeout=5000)
                data.change = float(change_text.replace(',', '').replace('+', '').replace('(', '').replace(')', '').replace('%', '').strip())
            except:
                pass

            # Extract high/low
            try:
                high_elem = await page.query_selector("[class*='highValue']")
                low_elem = await page.query_selector("[class*='lowValue']")
                if high_elem:
                    data.high = float(await high_elem.inner_text().replace(',', ''))
                if low_elem:
                    data.low = float(await low_elem.inner_text().replace(',', ''))
            except:
                pass

            # Estimate high/low if not found
            if data.high <= 0 and data.price > 0:
                data.high = data.price * 1.02
            if data.low <= 0 and data.price > 0:
                data.low = data.price * 0.98

            # Extract name
            try:
                title = await page.title()
                data.name = title.split('—')[0].strip() if '—' in title else title.strip()
            except:
                data.name = symbol

            await browser.close()

    except Exception as e:
        data.error = f"Error: {str(e)[:100]}"
        logger.error(f"Scraping error: {e}")

    return data


def get_fallback_data(symbol: str) -> StockData:
    """Get fallback data when TradingView is unavailable"""
    fallback = FALLBACK_DATA.get(symbol, {'price': 10.0, 'name': symbol})

    price = fallback['price']

    return StockData(
        symbol=symbol,
        name=fallback.get('name', symbol),
        price=price,
        high=price * 1.02,
        low=price * 0.98,
        change=0.0,
        change_percent=0.0,
        timestamp=datetime.now().isoformat(),
        error=None,
        is_fallback=True
    )


# ═══════════════════════════════════════════════════
# TECHNICAL ANALYSIS
# ═══════════════════════════════════════════════════

def calculate_fibonacci(data: StockData) -> FibonacciLevels:
    high = data.high if data.high > data.low else data.price * 1.02
    low = data.low if data.low > 0 else data.price * 0.98
    price = data.price

    diff = high - low
    if diff <= 0:
        diff = price * 0.04

    return FibonacciLevels(
        r3=round(high + diff * 0.618, 2),
        r2=round(high + diff * 0.382, 2),
        r1=round(high, 2),
        pivot=round((high + low + price) / 3, 2),
        s1=round(low, 2),
        s2=round(max(low - diff * 0.382, price * 0.85), 2),
        s3=round(max(low - diff * 0.618, price * 0.70), 2),
    )


def calculate_targets(data: StockData) -> PriceTargets:
    price = data.price
    if price <= 0:
        price = 10.0

    change_pct = abs(data.change_percent) if data.change_percent != 0 else 2.0
    volatility = max(change_pct, 1.0)

    return PriceTargets(
        tp1=round(price * (1 + volatility * 0.3 / 100), 2),
        tp2=round(price * (1 + volatility * 0.6 / 100), 2),
        tp3=round(price * (1 + volatility * 1.0 / 100), 2),
        sl=round(max(price * (1 - volatility * 0.5 / 100), price * 0.95), 2),
    )


def get_recommendation(data: StockData, fib: FibonacciLevels) -> str:
    price = data.price
    if price <= 0:
        return "⚪ لا توجد بيانات"

    if price > fib.r1:
        return "🟢 قوي - السعر فوق المقاومة"
    elif price > fib.pivot:
        return "🟡 إيجابي - فوق الارتكاز"
    elif price > fib.s1:
        return "🟠 محايد - بين الدعم والارتكاز"
    elif price > fib.s2:
        return "🔴 سلبي - تحت الدعم الأول"
    else:
        return "⚫ ضعيف - تحت الدعم الثاني"


# ═══════════════════════════════════════════════════
# MESSAGE FORMATTING
# ═══════════════════════════════════════════════════

def format_number(num: float) -> str:
    return f"{num:,.2f}"


def format_analysis(symbol: str, data: StockData, ar_name: str = '') -> str:
    if data.error and not data.is_fallback and data.price <= 0:
        return f"❌ <b>خطأ</b>\n\n<code>{symbol}</code>\n{data.error}"

    price = data.price
    change = data.change
    change_pct = data.change_percent

    fib = calculate_fibonacci(data)
    targets = calculate_targets(data)
    recommendation = get_recommendation(data, fib)

    trend_emoji = "🟢" if change >= 0 else "🔴"
    trend_arrow = "📈" if change >= 0 else "📉"
    trend_text = "صاعد" if change >= 0 else "هابط"

    fallback_warning = ""
    if data.is_fallback:
        fallback_warning = "\n⚠️ <i>بيانات تقديرية - TradingView غير متاح حالياً</i>\n"

    name_display = f" ({ar_name})" if ar_name else ""
    tv_link = f"https://www.tradingview.com/chart/?symbol={symbol}"

    message = f"""
{trend_emoji} <b>تحليل السهم</b> {trend_emoji}

📊 <b>{symbol}</b>{name_display}
💰 <b>السعر الحالي:</b> <code>{format_number(price)}</code> EGP
📈 <b>التغيير:</b> {change:+.2f} ({change_pct:+.2f}%)
🔺 <b>أعلى يومي:</b> <code>{format_number(data.high)}</code>
🔻 <b>أدنى يومي:</b> <code>{format_number(data.low)}</code>
{fallback_warning}
━━━━━━━━━━━━━━━
📐 <b>مستويات فيبوناتشي</b>
━━━━━━━━━━━━━━━
🔴 <b>R3 (مقاومة قوية):</b> <code>{format_number(fib.r3)}</code>
🟠 <b>R2 (مقاومة):</b> <code>{format_number(fib.r2)}</code>
🟡 <b>R1 (أقرب مقاومة):</b> <code>{format_number(fib.r1)}</code>
⚪ <b>Pivot:</b> <code>{format_number(fib.pivot)}</code>
🟢 <b>S1 (أقرب دعم):</b> <code>{format_number(fib.s1)}</code>
🔵 <b>S2 (دعم):</b> <code>{format_number(fib.s2)}</code>
🟣 <b>S3 (دعم قوي):</b> <code>{format_number(fib.s3)}</code>

━━━━━━━━━━━━━━━
🎯 <b>أهداف السعر</b>
━━━━━━━━━━━━━━━
🥉 <b>هدف 1 (محافظ):</b> <code>{format_number(targets.tp1)}</code>
🥈 <b>هدف 2 (معتدل):</b> <code>{format_number(targets.tp2)}</code>
🥇 <b>هدف 3 (جريء):</b> <code>{format_number(targets.tp3)}</code>
🛑 <b>وقف الخسارة:</b> <code>{format_number(targets.sl)}</code>

━━━━━━━━━━━━━━━
📊 <b>التوصية:</b> {recommendation}
━━━━━━━━━━━━━━━

🔗 <a href='{tv_link}'>📊 فتح الرسم البياني على TradingView</a>

⏰ <i>آخر تحديث: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</i>
"""
    return message


# ═══════════════════════════════════════════════════
# BOT HANDLERS
# ═══════════════════════════════════════════════════

WAITING_FOR_SYMBOLS = 1


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user

    welcome_text = (
        f"👋 أهلاً {user.first_name}!\n\n"
        "🤖 <b>بوت تحليل الأسهم المصرية</b>\n"
        "📊 يجلب البيانات من TradingView\n"
        "📐 يحسب فيبوناتشي وأهداف السعر\n"
        "⚠️ <i>ملاحظة: لو TradingView مش شغال، هستخدم بيانات تقديرية</i>\n\n"
        "اختر من القائمة:"
    )

    keyboard = [
        [InlineKeyboardButton("📊 تحليل جميع الأسهم", callback_data='analyze_all')],
        [InlineKeyboardButton("🔍 تحليل سهم يدوي", callback_data='manual')],
        [InlineKeyboardButton("📋 قائمة الأسهم", callback_data='list')],
        [InlineKeyboardButton("🗑️ مسح الكاش", callback_data='clear_cache')],
        [InlineKeyboardButton("❓ المساعدة", callback_data='help')],
    ]

    await update.message.reply_text(
        welcome_text,
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode='HTML'
    )


async def analyze_all(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    total = len(STOCKS_DICT)
    await query.edit_message_text(
        f"⏳ جاري تحليل <b>{total}</b> سهم...\n"
        f"⚠️ <i>لو TradingView مش شغال، هستخدم بيانات تقديرية</i>",
        parse_mode='HTML'
    )

    for idx, (symbol, ar_name) in enumerate(STOCKS_DICT.items(), 1):
        progress_msg = await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text=f"⏳ [{idx}/{total}] جاري تحليل {symbol}..."
        )

        data = await get_stock_data(symbol)
        message = format_analysis(symbol, data, ar_name)

        await context.bot.delete_message(
            chat_id=update.effective_chat.id,
            message_id=progress_msg.message_id
        )

        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text=message,
            parse_mode='HTML',
            disable_web_page_preview=True
        )

        await asyncio.sleep(1)

    keyboard = [[InlineKeyboardButton("🔙 القائمة الرئيسية", callback_data='menu')]]
    await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text="✅ تم الانتهاء من تحليل جميع الأسهم!",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def manual_entry(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    await query.edit_message_text(
        "🔍 <b>تحليل سهم يدوي</b>\n\n"
        "أرسل رمز السهم (مثال):\n"
        "• <code>HRHO</code> أو <code>EGX-HRHO</code>\n"
        "• <code>COMI</code> أو <code>EGX-COMI</code>\n\n"
        "⚠️ <i>لو TradingView مش شغال، هستخدم بيانات تقديرية</i>\n\n"
        "💡 <i>للإلغاء أرسل /cancel</i>",
        parse_mode='HTML'
    )

    return WAITING_FOR_SYMBOLS


async def process_symbols(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip().upper()
    symbols = [s.strip() for s in text.replace('،', ',').split(',')]
    symbols = list(dict.fromkeys(symbols))

    await update.message.reply_text(
        f"⏳ جاري تحليل <b>{len(symbols)}</b> سهم...\n"
        f"⚠️ <i>لو TradingView مش شغال، هستخدم بيانات تقديرية</i>",
        parse_mode='HTML'
    )

    for sym in symbols:
        if not sym.startswith('EGX-'):
            symbol = f"EGX-{sym}"
        else:
            symbol = sym

        ar_name = STOCKS_DICT.get(symbol, '')

        data = await get_stock_data(symbol)
        message = format_analysis(symbol, data, ar_name)

        await update.message.reply_text(
            message,
            parse_mode='HTML',
            disable_web_page_preview=True
        )

        await asyncio.sleep(1)

    keyboard = [[InlineKeyboardButton("🔙 القائمة الرئيسية", callback_data='menu')]]
    await update.message.reply_text(
        "✅ تم الانتهاء!",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

    return ConversationHandler.END


async def list_stocks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    text = "📋 <b>قائمة الأسهم المتاحة:</b>\n\n"
    for idx, (symbol, ar_name) in enumerate(STOCKS_DICT.items(), 1):
        text += f"{idx}. <code>{symbol}</code> — {ar_name}\n"

    text += (
        "\n━━━━━━━━━━━━━━━\n"
        "💡 <b>طريقة الاستخدام:</b>\n"
        "• اضغط 'تحليل جميع الأسهم' لتحليل الكل\n"
        "• اضغط 'تحليل سهم يدوي' وأرسل الرمز\n"
        "• مثال: <code>HRHO</code> أو <code>EGX-HRHO</code>"
    )

    keyboard = [[InlineKeyboardButton("🔙 القائمة الرئيسية", callback_data='menu')]]
    await query.edit_message_text(
        text, parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def clear_cache_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    cache.clear()

    keyboard = [[InlineKeyboardButton("🔙 القائمة الرئيسية", callback_data='menu')]]
    await query.edit_message_text(
        "🗑️ <b>تم مسح الكاش بنجاح!</b>",
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    help_text = (
        "❓ <b>المساعدة</b>\n\n"
        "📊 <b>تحليل جميع الأسهم:</b>\n"
        "يحلل كل الأسهم المسجلة في البوت\n\n"
        "🔍 <b>تحليل سهم يدوي:</b>\n"
        "أرسل رمز السهم (مثال: HRHO, COMI)\n\n"
        "⚠️ <b>ملاحظة مهمة:</b>\n"
        "لو TradingView مش شغال، البوت يستخدم\n"
        "بيانات تقديرية (Fallback Data)\n\n"
        "📐 <b>مستويات فيبوناتشي:</b>\n"
        "• R1 = أقرب مقاومة (أعلى يومي)\n"
        "• R2 = مقاومة أعلى\n"
        "• R3 = أقوى مقاومة\n"
        "• S1 = أقرب دعم (أدنى يومي)\n"
        "• S2 = دعم أقل\n"
        "• S3 = أقوى دعم\n\n"
        "🎯 <b>أهداف السعر:</b>\n"
        "دايماً فوق السعر الحالي ومش سالبة"
    )

    keyboard = [[InlineKeyboardButton("🔙 القائمة الرئيسية", callback_data='menu')]]
    await query.edit_message_text(
        help_text, parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def back_to_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    keyboard = [
        [InlineKeyboardButton("📊 تحليل جميع الأسهم", callback_data='analyze_all')],
        [InlineKeyboardButton("🔍 تحليل سهم يدوي", callback_data='manual')],
        [InlineKeyboardButton("📋 قائمة الأسهم", callback_data='list')],
        [InlineKeyboardButton("🗑️ مسح الكاش", callback_data='clear_cache')],
        [InlineKeyboardButton("❓ المساعدة", callback_data='help')],
    ]

    await query.edit_message_text(
        "🤖 <b>بوت تحليل الأسهم المصرية</b>\n\n"
        "⚠️ <i>لو TradingView مش شغال، هستخدم بيانات تقديرية</i>\n\n"
        "اختر من القائمة:",
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [[InlineKeyboardButton("🔙 القائمة الرئيسية", callback_data='menu')]]
    await update.message.reply_text(
        "❌ تم الإلغاء.",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )
    return ConversationHandler.END


async def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    logger.error(f"Update {update} caused error: {context.error}")
    try:
        if update and update.effective_message:
            await update.effective_message.reply_text(
                "❌ حدث خطأ. جرب مرة أخرى."
            )
    except:
        pass


# ═══════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════

def main():
    if not TELEGRAM_BOT_TOKEN or TELEGRAM_BOT_TOKEN == 'YOUR_BOT_TOKEN_HERE':
        logger.error("❌ TELEGRAM_BOT_TOKEN not set!")
        print("\n" + "="*50)
        print("ERROR: Please set TELEGRAM_BOT_TOKEN in .env file")
        print("="*50 + "\n")
        return

    logger.info("🚀 Starting Stock Analysis Bot...")
    logger.info(f"📊 Stocks configured: {len(STOCKS_DICT)}")
    logger.info(f"⏱️ Cache duration: {CACHE_DURATION}s")

    application = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    conv_handler = ConversationHandler(
        entry_points=[CallbackQueryHandler(manual_entry, pattern='^manual$')],
        states={
            WAITING_FOR_SYMBOLS: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, process_symbols)
            ],
        },
        fallbacks=[CommandHandler('cancel', cancel)],
    )

    application.add_handler(CommandHandler('start', start))
    application.add_handler(conv_handler)
    application.add_handler(CallbackQueryHandler(analyze_all, pattern='^analyze_all$'))
    application.add_handler(CallbackQueryHandler(list_stocks, pattern='^list$'))
    application.add_handler(CallbackQueryHandler(clear_cache_cmd, pattern='^clear_cache$'))
    application.add_handler(CallbackQueryHandler(help_cmd, pattern='^help$'))
    application.add_handler(CallbackQueryHandler(back_to_menu, pattern='^menu$'))
    application.add_error_handler(error_handler)

    logger.info("✅ Bot is running! Press Ctrl+C to stop.")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == '__main__':
    main()
