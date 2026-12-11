"""
stripe_service.py — Stripe Checkout (United States / USD, UAE / AED).

Uses Stripe's REST API directly through `requests`, so nothing new to install.
Env vars: STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET, BASE_URL (e.g. https://kairu.us)
Amounts are sent in the smallest unit (cents / fils).
"""
import hashlib
import hmac
import os
import time

import requests


class StripeService:
    BASE = 'https://api.stripe.com/v1'

    def __init__(self, currency_code):
        self.currency = currency_code.lower()
        self.secret = os.getenv('STRIPE_SECRET_KEY')
        self.webhook_secret = os.getenv('STRIPE_WEBHOOK_SECRET')
        self.base_url = (os.getenv('BASE_URL') or '').rstrip('/')

    def _headers(self):
        return {'Authorization': f'Bearer {self.secret}'}

    @staticmethod
    def to_minor(amount):
        return int(round(float(amount) * 100))

    def create_checkout_session(self, email, amount, order_id, description):
        """Start a hosted Stripe Checkout page. Returns {'success', 'session_id', 'url'}."""
        if not self.secret:
            return {'success': False, 'message': 'Payments are not configured yet.'}
        data = {
            'mode': 'payment',
            # Stripe swaps {CHECKOUT_SESSION_ID} for the real id on redirect
            'success_url': f'{self.base_url}/stripe/success?session_id={{CHECKOUT_SESSION_ID}}',
            'cancel_url': f'{self.base_url}/orders',
            'customer_email': email,
            'client_reference_id': str(order_id),
            'metadata[order_id]': str(order_id),
            'line_items[0][quantity]': '1',
            'line_items[0][price_data][currency]': self.currency,
            'line_items[0][price_data][unit_amount]': str(self.to_minor(amount)),
            'line_items[0][price_data][product_data][name]': description,
        }
        try:
            r = requests.post(f'{self.BASE}/checkout/sessions', data=data,
                              headers=self._headers(), timeout=30)
            body = r.json()
            if r.ok and body.get('url'):
                return {'success': True, 'session_id': body['id'], 'url': body['url']}
            return {'success': False,
                    'message': (body.get('error') or {}).get('message', 'Stripe error')}
        except (requests.exceptions.RequestException, ValueError) as e:
            return {'success': False, 'message': str(e)}

    def retrieve_session(self, session_id):
        """Ask Stripe what happened. Never trust the browser redirect alone."""
        if not self.secret:
            return {'success': False, 'message': 'Payments are not configured yet.'}
        try:
            r = requests.get(f'{self.BASE}/checkout/sessions/{session_id}',
                             headers=self._headers(), timeout=30)
            body = r.json()
            if not r.ok:
                return {'success': False,
                        'message': (body.get('error') or {}).get('message', 'Stripe error')}
            return {
                'success': True,
                'paid': body.get('payment_status') == 'paid',
                'expired': body.get('status') == 'expired',
                'amount_total': body.get('amount_total'),
                'currency': body.get('currency'),
                'payment_intent': body.get('payment_intent'),
            }
        except (requests.exceptions.RequestException, ValueError) as e:
            return {'success': False, 'message': str(e)}

    def valid_signature(self, raw_body, header, tolerance=300):
        """Webhook check: HMAC-SHA256 of '<timestamp>.<raw body>' with the signing secret."""
        if not (self.webhook_secret and header):
            return False
        timestamp, signatures = None, []
        for item in header.split(','):
            key, _, value = item.strip().partition('=')
            if key == 't':
                timestamp = value
            elif key == 'v1':
                signatures.append(value)
        try:
            if not signatures or abs(time.time() - int(timestamp)) > tolerance:
                return False
        except (TypeError, ValueError):
            return False
        expected = hmac.new(self.webhook_secret.encode(),
                            f'{timestamp}.'.encode() + raw_body, hashlib.sha256).hexdigest()
        return any(hmac.compare_digest(expected, s) for s in signatures)
