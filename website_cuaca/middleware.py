# website_cuaca/middleware.py
from django.core.cache import cache
from django.http import JsonResponse
from functools import wraps
import hashlib

class RateLimitMiddleware:
    """
    Middleware untuk membatasi jumlah request per IP address
    """
    def __init__(self, get_response):
        self.get_response = get_response
    
    def __call__(self, request):
        # Hanya apply rate limit untuk API endpoint cuaca
        if request.path.startswith('/api/weather/'):
            # Get IP address
            ip = self.get_client_ip(request)
            
            # Buat cache key berdasarkan IP
            cache_key = f'rate_limit_{ip}'
            
            # Cek jumlah request dalam 1 menit terakhir
            request_count = cache.get(cache_key, 0)
            
            # Batas: 10 request per menit per IP
            MAX_REQUESTS_PER_MINUTE = 10
            
            if request_count >= MAX_REQUESTS_PER_MINUTE:
                return JsonResponse({
                    'error': 'Terlalu banyak permintaan. Silakan tunggu sebentar dan coba lagi.',
                    'retry_after': 60
                }, status=429)
            
            # Increment counter
            cache.set(cache_key, request_count + 1, 60)  # Expire dalam 60 detik
        
        response = self.get_response(request)
        return response
    
    def get_client_ip(self, request):
        """
        Mendapatkan IP address client dengan benar, termasuk dari proxy
        """
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0].strip()
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip


class DailyQuotaMiddleware:
    """
    Middleware untuk membatasi total request per hari
    """
    def __init__(self, get_response):
        self.get_response = get_response
    
    def __call__(self, request):
        if request.path.startswith('/api/weather/'):
            # Key untuk daily quota
            daily_key = 'daily_weather_requests'
            
            # Cek quota harian
            daily_count = cache.get(daily_key, 0)
            
            # Batas: 1000 request per hari untuk semua user
            MAX_DAILY_REQUESTS = 1000
            
            if daily_count >= MAX_DAILY_REQUESTS:
                return JsonResponse({
                    'error': 'Kuota harian telah tercapai. Silakan coba lagi besok.',
                    'quota_reset': 'Besok pukul 00:00 WIB'
                }, status=429)
            
            # Increment daily counter (expire dalam 24 jam)
            cache.set(daily_key, daily_count + 1, 86400)
        
        response = self.get_response(request)
        return response


def rate_limit(max_requests=5, window=60):
    """
    Decorator untuk rate limiting pada view function
    
    Usage:
    @rate_limit(max_requests=10, window=60)
    def my_view(request):
        ...
    """
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            # Get IP
            x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
            if x_forwarded_for:
                ip = x_forwarded_for.split(',')[0].strip()
            else:
                ip = request.META.get('REMOTE_ADDR')
            
            # Create cache key
            cache_key = f'rl_{view_func.__name__}_{ip}'
            
            # Check rate limit
            requests = cache.get(cache_key, 0)
            
            if requests >= max_requests:
                return JsonResponse({
                    'error': f'Rate limit exceeded. Maximum {max_requests} requests per {window} seconds.',
                    'retry_after': window
                }, status=429)
            
            # Increment counter
            cache.set(cache_key, requests + 1, window)
            
            return view_func(request, *args, **kwargs)
        
        return wrapper
    return decorator