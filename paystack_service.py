"""
paystack_service.py — Paystack payments (South Africa / ZAR, Nigeria / NGN).

Env vars: PAYSTACK_SECRET_KEY, BASE_URL (e.g. https://kairu.co.za)
Amounts are sent to Paystack in the smallest unit (cents / kobo).
"""
import hashlib
import hmac
import os

import requests


class PaystackService:
    BASE = 'https://api.paystack.co'

    def __init__(self, currency_code):
        self.currency = currency_code
        self.secret = os.getenv('PAYSTACK_SECRET_KEY')
        self.callback_url = f"{(os.getenv('BASE_URL') or '').rstrip('/')}/paystack/callback"

    def _headers(self):
        return {'Authorization': f'Bearer {self.secret}', 'Content-Type': 'application/json'}

    @staticmethod
    def to_minor(amount):
        return int(round(float(amount) * 100))

    def initialize(self, email, amount, reference, metadata=None):
        """Start a hosted checkout. Returns {'success', 'authorization_url', ...}."""
        if not self.secret:
            return {'success': False, 'message': 'Payments are not configured yet.'}
        payload = {
            'email': email,
            'amount': self.to_minor(amount),
            'currency': self.currency,
            'reference': reference,
            'callback_url': self.callback_url,
            'metadata': metadata or {},
        }
        try:
            r = requests.post(f'{self.BASE}/transaction/initialize',
                              json=payload, headers=self._headers(), timeout=30)
            data = r.json()
            if r.ok and data.get('status'):
                d = data['data']
                return {'success': True, 'authorization_url': d['authorization_url'],
                        'reference': d['reference']}
            return {'success': False, 'message': data.get('message', 'Paystack error')}
        except (requests.exceptions.RequestException, ValueError) as e:
            return {'success': False, 'message': str(e)}

    def verify(self, reference):
        """Ask Paystack what happened to a reference. Never trust the browser redirect alone."""
        if not self.secret:
            return {'success': False, 'message': 'Payments are not configured yet.'}
        try:
            r = requests.get(f'{self.BASE}/transaction/verify/{reference}',
                             headers=self._headers(), timeout=30)
            data = r.json()
            if not (r.ok and data.get('status')):
                return {'success': False, 'message': data.get('message', 'Verification failed')}
            d = data['data']
            return {
                'success': True,
                'state': d.get('status'),            # success / failed / abandoned / pending ...
                'paid': d.get('status') == 'success',
                'amount_minor': d.get('amount'),
                'currency': d.get('currency'),
                'paystack_id': d.get('id'),
                'gateway_response': d.get('gateway_response', ''),
            }
        except (requests.exceptions.RequestException, ValueError) as e:
            return {'success': False, 'message': str(e)}

    def valid_signature(self, raw_body, signature):
        """Webhook authenticity check: HMAC-SHA512 of the raw body with the secret key."""
        if not (self.secret and signature):
            return False
        expected = hmac.new(self.secret.encode(), raw_body, hashlib.sha512).hexdigest()
        return hmac.compare_digest(expected, signature)
