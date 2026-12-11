"""
markets.py — one codebase, one deployment per market.

Set the MARKET env var on each Render service (KE, ZA, NG, US, AE).
Everything that differs between countries lives here, so app.py,
the AI agent and the templates never hardcode a currency, country
or payment provider again.

Optional per-deployment overrides (env vars):
    COMPANY_PHONE, CONTACT_EMAIL, COMPANY_ADDRESS, SITE_DOMAIN
"""
import os

MARKETS = {
    'KE': dict(
        name='Kenya', domain='kairu.co.ke',
        currency_code='KES', currency_symbol='KSh', symbol_space=True,
        payment='mpesa', phone_cc='254', phone_example='0712 345 678',
        tax_label='VAT', tax_rate=0.16,
        phone='+254711604885',
        email='kairucommunications@gmail.com',
        address='123 Nyali, impala street, Mombasa, Kenya',
    ),
    'ZA': dict(
        name='South Africa', domain='',
        currency_code='ZAR', currency_symbol='R', symbol_space=False,
        payment='paystack', phone_cc='27', phone_example='082 123 4567',
        tax_label='VAT', tax_rate=0.15,
        phone='', email='kairucommunications@gmail.com', address='',
    ),
    'NG': dict(
        name='Nigeria', domain='',
        currency_code='NGN', currency_symbol='₦', symbol_space=False,
        payment='paystack', phone_cc='234', phone_example='0803 123 4567',
        tax_label='VAT', tax_rate=0.075,
        phone='', email='kairucommunications@gmail.com', address='',
    ),
    'US': dict(
        name='United States', domain='',
        currency_code='USD', currency_symbol='$', symbol_space=False,
        payment='stripe', phone_cc='1', phone_example='(555) 123-4567',
        tax_label='Sales tax', tax_rate=0.0,   # varies by state — not applied yet
        phone='', email='kairucommunications@gmail.com', address='',
    ),
    'AE': dict(
        name='United Arab Emirates', domain='',
        currency_code='AED', currency_symbol='AED', symbol_space=True,
        payment='cod', phone_cc='971', phone_example='050 123 4567',
        tax_label='VAT', tax_rate=0.05,
        phone='', email='kairucommunications@gmail.com', address='',
    ),
}

CODE = os.environ.get('MARKET', 'KE').strip().upper()
if CODE not in MARKETS:
    print(f"⚠️  Unknown MARKET '{CODE}', falling back to KE")
    CODE = 'KE'

MARKET = dict(MARKETS[CODE], code=CODE)

# Per-deployment overrides
MARKET['phone'] = os.environ.get('COMPANY_PHONE', MARKET['phone'])
MARKET['email'] = os.environ.get('CONTACT_EMAIL', MARKET['email'])
MARKET['address'] = os.environ.get('COMPANY_ADDRESS', MARKET['address'])
MARKET['domain'] = os.environ.get('SITE_DOMAIN', MARKET['domain'])
_provider = os.environ.get('PAYMENT_PROVIDER', '').strip().lower()
if _provider in ('mpesa', 'paystack', 'stripe', 'cod'):
    MARKET['payment'] = _provider


def _parse_sites():
    """MARKET_SITES="KE=https://kairu.co.ke,ZA=https://kairu.co.za,US=https://..." -> footer country switcher."""
    sites = []
    for part in os.environ.get('MARKET_SITES', '').split(','):
        code, _, url = part.strip().partition('=')
        code = code.strip().upper()
        if code in MARKETS and url.strip():
            sites.append(dict(code=code, name=MARKETS[code]['name'], url=url.strip(), current=(code == CODE)))
    return sites


MARKET_SITES = _parse_sites()


def money(amount):
    """Format an amount in this market's currency, e.g. 'R1,250.00' or 'KSh 1,250.00'."""
    try:
        value = f"{float(amount):,.2f}"
    except (TypeError, ValueError):
        value = "0.00"
    sep = ' ' if MARKET['symbol_space'] else ''
    return f"{MARKET['currency_symbol']}{sep}{value}"
