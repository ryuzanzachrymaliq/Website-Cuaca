from django.shortcuts import render, redirect
from django.http import JsonResponse
from django.conf import settings
from django.views.decorators.http import require_http_methods
from django.views.decorators.cache import cache_page
from django.core.cache import cache
import requests
import json
import logging
from datetime import datetime
import re

# Setup logging
logger = logging.getLogger('weather_api')

# Daftar kota yang diizinkan (whitelist)
ALLOWED_CITIES = [
    'jakarta', 'bandung', 'surabaya', 'yogyakarta', 'bali', 'medan',
    'semarang', 'makassar', 'palembang', 'bogor', 'depok', 'tangerang',
    'bekasi', 'malang', 'solo', 'balikpapan', 'pontianak', 'manado'
]

def validate_city_name(city):
    """
    Validasi nama kota untuk mencegah injection attacks
    """
    if not city or len(city.strip()) == 0:
        return False, "Nama kota tidak boleh kosong"
    
    # Hapus whitespace berlebih
    city = city.strip()
    
    # Batasi panjang maksimal
    if len(city) > 50:
        return False, "Nama kota terlalu panjang"
    
    # Hanya izinkan huruf, spasi, dan tanda hubung
    if not re.match(r'^[a-zA-Z\s\-]+$', city):
        return False, "Nama kota hanya boleh berisi huruf, spasi, dan tanda hubung"
    
    # Cek apakah kota ada dalam whitelist (case-insensitive)
    city_lower = city.lower()
    if city_lower not in ALLOWED_CITIES:
        # Log suspicious activity
        logger.warning(f"Attempt to access unauthorized city: {city}")
        return False, "Maaf, kota tersebut belum tersedia dalam sistem kami"
    
    return True, city


def get_weather_from_cache(city):
    """
    Ambil data cuaca dari cache jika ada
    """
    cache_key = f'weather_data_{city.lower()}'
    return cache.get(cache_key)


def set_weather_to_cache(city, data, timeout=300):
    """
    Simpan data cuaca ke cache (5 menit)
    """
    cache_key = f'weather_data_{city.lower()}'
    cache.set(cache_key, data, timeout)


@require_http_methods(["GET"])

def get_weather(request):
    """
    API endpoint untuk mendapatkan data cuaca dengan rate limiting dan caching
    """
    city = request.GET.get('city', '').strip()
    
    # Validasi input
    is_valid, result = validate_city_name(city)
    if not is_valid:
        logger.warning(f"Invalid city input: {city} from IP: {get_client_ip(request)}")
        return JsonResponse({'error': result}, status=400)
    
    city = result  # Gunakan city yang sudah divalidasi
    
    # Cek cache terlebih dahulu
    cached_data = get_weather_from_cache(city)
    if cached_data:
        logger.info(f"Cache hit for city: {city}")
        return JsonResponse(cached_data)
    
    logger.info(f"Cache miss for city: {city}, fetching from API")
    
    try:
        # Geocoding
        geocoding_url = "https://maps.googleapis.com/maps/api/geocode/json"
        geocoding_params = {
            'address': f"{city}, Indonesia",
            'key': settings.GOOGLE_CLOUD_API_KEY
        }
        
        try:
            geo_response = requests.get(
                geocoding_url, 
                params=geocoding_params, 
                timeout=10
            )
            geo_response.raise_for_status()
        except requests.exceptions.Timeout:
            logger.error(f"Geocoding timeout for city: {city}")
            return JsonResponse({
                'error': 'Koneksi timeout, silakan coba lagi'
            }, status=408)
        except requests.exceptions.RequestException as e:
            logger.error(f"Geocoding error for city {city}: {str(e)}")
            return JsonResponse({
                'error': 'Gagal terhubung ke layanan geocoding'
            }, status=503)
        
        geo_data = geo_response.json()
        
        if geo_data.get('status') != 'OK':
            logger.warning(f"Geocoding failed for city {city}: {geo_data.get('status')}")
            return JsonResponse({
                'error': 'Kota tidak ditemukan'
            }, status=404)
        
        if not geo_data.get('results'):
            return JsonResponse({
                'error': 'Tidak ada hasil untuk kota tersebut'
            }, status=404)
        
        location = geo_data['results'][0]['geometry']['location']
        formatted_address = geo_data['results'][0]['formatted_address']
        lat = location['lat']
        lng = location['lng']
        
        # Weather API
        weather_url = "https://weather.googleapis.com/v1/currentConditions:lookup"
        weather_params = {
            'key': settings.GOOGLE_CLOUD_API_KEY,
            'location.latitude': lat,
            'location.longitude': lng,
        }
        
        try:
            weather_response = requests.get(
                weather_url, 
                params=weather_params, 
                timeout=10
            )
        except requests.exceptions.Timeout:
            logger.error(f"Weather API timeout for city: {city}")
            return JsonResponse({
                'error': 'Koneksi timeout saat mengambil data cuaca'
            }, status=408)
        except requests.exceptions.RequestException as e:
            logger.error(f"Weather API error for city {city}: {str(e)}")
            return JsonResponse({
                'error': 'Gagal terhubung ke layanan cuaca'
            }, status=503)
        
        if weather_response.status_code == 200:
            data = weather_response.json()
            
            # Helper functions
            def safe_get(obj, *keys, default=None):
                for key in keys:
                    if isinstance(obj, dict):
                        obj = obj.get(key)
                    else:
                        return default
                    if obj is None:
                        return default
                return obj if obj is not None else default
            
            def to_float(value, default=0.0):
                try:
                    if isinstance(value, (int, float)):
                        return float(value)
                    elif isinstance(value, str):
                        return float(value)
                    else:
                        return default
                except (ValueError, TypeError):
                    return default
            
            def to_int(value, default=0):
                try:
                    if isinstance(value, (int, float)):
                        return int(value)
                    elif isinstance(value, str):
                        return int(float(value))
                    else:
                        return default
                except (ValueError, TypeError):
                    return default
            
            # Parse data
            temp_data = data.get('temperature', {})
            temp_celsius = to_float(safe_get(temp_data, 'degrees'), 28.0)
            
            feels_data = data.get('feelsLikeTemperature', {})
            feels_like_celsius = to_float(safe_get(feels_data, 'degrees'), 30.0)
            
            humidity = to_int(data.get('relativeHumidity'), 75)
            
            wind_data = data.get('wind', {})
            wind_speed_kmh = to_float(safe_get(wind_data, 'speed', 'value'), 18.0)
            wind_speed_ms = wind_speed_kmh / 3.6
            wind_direction = to_int(safe_get(wind_data, 'direction', 'degrees'), 180)
            
            weather_condition = data.get('weatherCondition', {})
            description_data = safe_get(weather_condition, 'description', default={})
            description = str(safe_get(description_data, 'text', default='Cerah berawan'))
            
            pressure_data = data.get('airPressure', {})
            pressure = to_int(safe_get(pressure_data, 'meanSeaLevelMillibars'), 1012)
            
            visibility_data = data.get('visibility', {})
            visibility_km = to_float(safe_get(visibility_data, 'distance'), 10.0)
            
            clouds = to_int(data.get('cloudCover'), 25)
            
            precipitation_data = data.get('precipitation', {})
            qpf_data = safe_get(precipitation_data, 'qpf', default={})
            rainfall = to_float(safe_get(qpf_data, 'quantity'), 0.0)
            
            uv_index = to_int(data.get('uvIndex'), 0)
            
            current_hour = datetime.now().hour
            
            # Import fungsi rekomendasi
            from website_cuaca.views import get_weather_recommendations
            
            recommendations_data = get_weather_recommendations(
                temp=temp_celsius,
                humidity=humidity,
                wind_speed=wind_speed_ms,
                description=description,
                uv_index=uv_index,
                rainfall=rainfall,
                hour=current_hour
            )
            
            weather_data = {
                'location': formatted_address,
                'temperature': round(temp_celsius, 1),
                'feels_like': round(feels_like_celsius, 1),
                'humidity': humidity,
                'wind_speed': round(wind_speed_ms, 1),
                'wind_direction': wind_direction,
                'description': description,
                'pressure': pressure,
                'visibility': round(visibility_km, 1),
                'clouds': clouds,
                'sunrise': None,
                'sunset': None,
                'rainfall': round(rainfall, 2),
                'uv_index': uv_index,
                'coordinates': {
                    'lat': lat,
                    'lon': lng
                },
                'recommendations': recommendations_data['recommendations'],
                'warnings': recommendations_data['warnings'],
                'clothing_tips': recommendations_data['clothing_tips'],
                'activity_tips': recommendations_data['activity_tips'],
                'time_period': recommendations_data['time_period']
            }
            
            # Simpan ke cache
            set_weather_to_cache(city, weather_data, timeout=300)
            
            logger.info(f"Successfully fetched weather for {city}")
            return JsonResponse(weather_data)
            
        elif weather_response.status_code == 403:
            logger.error("API key invalid or quota exceeded")
            return JsonResponse({
                'error': 'Layanan cuaca sedang tidak tersedia. Silakan coba lagi nanti.'
            }, status=503)
        elif weather_response.status_code == 429:
            logger.warning("Rate limit exceeded from Google API")
            return JsonResponse({
                'error': 'Terlalu banyak permintaan. Silakan coba beberapa saat lagi.'
            }, status=429)
        else:
            logger.error(f"Weather API error: {weather_response.status_code}")
            return JsonResponse({
                'error': f'Gagal mengambil data cuaca'
            }, status=weather_response.status_code)
        
    except Exception as e:
        logger.exception(f"Unexpected error while fetching weather for {city}: {str(e)}")
        return JsonResponse({
            'error': 'Terjadi kesalahan pada server. Silakan coba lagi nanti.'
        }, status=500)


def get_client_ip(request):
    """Helper function untuk mendapatkan IP client"""
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        ip = x_forwarded_for.split(',')[0].strip()
    else:
        ip = request.META.get('REMOTE_ADDR')
    return ip

def index(request):
    return render(request, 'index.html')

def home(request):
    try:
        with open('feedbacks.json', 'r') as f:
            all_feedbacks = json.load(f)
            feedbacks = sorted(all_feedbacks, key=lambda x: x['date'], reverse=True)[:6]
    except FileNotFoundError:
        feedbacks = []
    
    return render(request, 'home.html', {'feedbacks': feedbacks})

def about(request):
    team_members = [
        {
            'name': 'Ryu',
            'nim': '0110225082',
            'role': 'Ketua Kelompok',
            'photo': 'https://iili.io/fkjlYAJ.md.jpg'
        },
        {
            'name': 'Zufar Muzhaffar Aflah',
            'nim': '0110225029',
            'role': 'Backend Developer',
            'photo': 'https://iili.io/fkjlR8g.jpg'
        },
        {
            'name': 'Tengku Erlangga',
            'nim': '0110225136',
            'role': 'Frontend Developer',
            'photo': 'https://iili.io/fkjEBus.png'
        },
        {
            'name': 'Freeze',
            'nim': '0110225124',
            'role': 'UI/UX Designer',
            'photo': 'https://iili.io/fkNJ91t.md.jpg'
        },
        {
            'name': 'Zulfikri Hasibuan',
            'nim': '0110225063',
            'role': 'Tester & Documentation',
            'photo': 'https://iili.io/fkwbGYx.md.jpg'
        }
    ]
    return render(request, 'about.html', {'team_members': team_members})

def gallery(request):
    gallery_items = [
        {
            'title': 'Cuaca Cerah Jakarta',
            'description': 'Dokumentasi cuaca cerah di Jakarta',
            'image': 'https://cms.disway.id/uploads/e9bd739edfb5d334a26f577365424d5e.jpg',
            'date': '2025-01-15'
        },
        {
            'title': 'Hujan di Bandung',
            'description': 'Suasana hujan di kota Bandung',
            'image': 'https://assets.promediateknologi.id/crop/0x0:0x0/0x0/webp/photo/p3/144/2024/10/25/pradamas-gifarry-Hl5XYS6u5TY-unsplash-3738951893.jpg',
            'date': '2024-01-14'
        },
        {
            'title': 'Kabut Pagi Bogor',
            'description': 'Kabut pagi yang indah di Bogor',
            'image': 'https://pixnio.com/free-images/2024/06/03/2024-06-03-10-03-04-1344x896.jpg',
            'date': '2024-01-13'
        },
        {
            'title': 'Senja di Bali',
            'description': 'Pemandangan senja yang menawan',
            'image': 'https://redaksi.pens.ac.id/wp-content/uploads/2020/05/IMG_0468-1280x640.jpg',
            'date': '2020-01-12'
        },
        {
            'title': 'Awan Tebal Surabaya',
            'description': 'Formasi awan yang menarik',
            'image': 'https://img.merahputih.com/media/4b/e9/9d/4be99d9db68187a4b8f861eb650a522c.jpg',
            'date': '2025-01-11'
        },
        {
            'title': 'Cuaca Yogyakarta',
            'description': 'Cuaca cerah di Yogyakarta',
            'image': 'https://bb71d2eac085c69b0.erhj.net/1744843505-579963/17486523556426-xPxr6S9rOK.jpg',
            'date': '2025-01-10'
        }
    ]
    return render(request, 'gallery.html', {'gallery_items': gallery_items})

def feedback(request):
    if request.method == 'POST':
        name = request.POST.get('name')
        rating = request.POST.get('rating')
        feedback_text = request.POST.get('feedback')
        
        try:
            try:
                with open('feedbacks.json', 'r') as f:
                    feedbacks = json.load(f)
            except FileNotFoundError:
                feedbacks = []
            
            new_feedback = {
                'id': len(feedbacks) + 1,
                'name': name,
                'rating': int(rating),
                'feedback': feedback_text,
                'date': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            }
            feedbacks.append(new_feedback)
            
            with open('feedbacks.json', 'w') as f:
                json.dump(feedbacks, f, indent=4)
            
            return redirect('home')
        except Exception as e:
            error = str(e)
            return render(request, 'feedback.html', {'error': error})
    
    return render(request, 'feedback.html')

def cuaca(request):
    return render(request, 'cuaca.html')

def get_weather_recommendations(temp, humidity, wind_speed, description, uv_index, rainfall, hour):
    """
    Memberikan rekomendasi aktivitas yang komprehensif dan kontekstual berdasarkan kondisi cuaca
    
    Parameters:
    - temp: suhu dalam celsius
    - humidity: kelembaban dalam persen
    - wind_speed: kecepatan angin dalam m/s
    - description: deskripsi cuaca
    - uv_index: indeks UV
    - rainfall: curah hujan dalam mm
    - hour: jam saat ini (0-23)
    
    Returns:
    - dict dengan recommendations, warnings, clothing_tips, dan activity_tips
    """
    recommendations = []
    warnings = []
    clothing_tips = []
    activity_tips = []
    
    # Tentukan periode waktu
    if 5 <= hour < 10:
        time_period = "pagi"
    elif 10 <= hour < 15:
        time_period = "siang"
    elif 15 <= hour < 18:
        time_period = "sore"
    else:
        time_period = "malam"
    
    # Deteksi kondisi cuaca dari deskripsi
    desc_lower = description.lower()
    is_raining = 'hujan' in desc_lower or 'rain' in desc_lower or rainfall > 0
    is_heavy_rain = rainfall > 5 or 'lebat' in desc_lower or 'heavy' in desc_lower
    is_sunny = 'cerah' in desc_lower or 'sunny' in desc_lower or 'clear' in desc_lower
    is_cloudy = 'berawan' in desc_lower or 'cloudy' in desc_lower or 'cloud' in desc_lower
    is_foggy = 'kabut' in desc_lower or 'fog' in desc_lower or 'mist' in desc_lower
    is_stormy = 'petir' in desc_lower or 'thunder' in desc_lower or 'storm' in desc_lower
    
    # ========== ANALISIS SUHU ==========
    if temp < 18:
        # Sangat Dingin
        clothing_tips.append("🧥 Kenakan jaket tebal atau mantel untuk menghangatkan tubuh")
        clothing_tips.append("🧣 Gunakan syal, sarung tangan, atau aksesoris hangat lainnya")
        recommendations.append("☕ Nikmati minuman hangat seperti teh, kopi, atau cokelat panas")
        recommendations.append("🍲 Waktu yang tepat untuk makan sup atau makanan berkuah hangat")
        warnings.append("❄️ Suhu sangat dingin! Jaga kehangatan tubuh, terutama untuk anak-anak dan lansia")
        
        if time_period == "pagi":
            activity_tips.append("🏃 Cocok untuk olahraga pagi dengan udara segar, tapi pastikan pemanasan cukup")
        elif time_period == "malam":
            activity_tips.append("🔥 Berkumpul di dalam ruangan dengan keluarga sambil menikmati kehangatan")
    
    elif 18 <= temp < 22:
        # Dingin - Sejuk
        clothing_tips.append("👕 Gunakan jaket ringan atau cardigan yang nyaman")
        clothing_tips.append("👖 Celana panjang lebih nyaman daripada celana pendek")
        recommendations.append("🌤️ Suhu sejuk dan nyaman untuk berbagai aktivitas")
        
        if time_period == "pagi":
            activity_tips.append("🏃‍♀️ Kondisi ideal untuk jogging, lari pagi, atau bersepeda")
            activity_tips.append("🧘 Cocok untuk yoga outdoor atau senam pagi di taman")
        elif time_period == "sore":
            activity_tips.append("⚽ Waktu sempurna untuk olahraga tim seperti futsal atau basket")
    
    elif 22 <= temp <= 27:
        # Nyaman
        clothing_tips.append("👕 Pakaian kasual dan nyaman sudah cukup")
        clothing_tips.append("👟 Gunakan sepatu yang breathable untuk kenyamanan maksimal")
        recommendations.append("✨ Suhu optimal untuk hampir semua jenis aktivitas!")
        
        if not is_raining:
            recommendations.append("🌳 Cuaca sempurna untuk piknik atau aktivitas outdoor bersama keluarga")
            if time_period == "pagi":
                activity_tips.append("🚴‍♂️ Kondisi terbaik untuk bersepeda atau jalan santai pagi")
            elif time_period == "sore":
                activity_tips.append("🏞️ Ideal untuk wisata alam, mendaki, atau fotografi outdoor")
    
    elif 28 <= temp <= 31:
        # Panas
        clothing_tips.append("👕 Kenakan pakaian berbahan katun tipis yang menyerap keringat")
        clothing_tips.append("🧢 Gunakan topi atau kacamata hitam saat keluar ruangan")
        warnings.append("☀️ Cuaca cukup panas! Pastikan minum air putih minimal 2 liter")
        warnings.append("💧 Hindari dehidrasi dengan membawa botol minum kemana-mana")
        
        if time_period == "siang":
            warnings.append("⏰ Hindari aktivitas berat di luar ruangan antara jam 11 siang - 3 sore")
            activity_tips.append("🏢 Lebih nyaman beraktivitas di dalam ruangan ber-AC")
            activity_tips.append("🏊 Pertimbangkan berenang atau bermain air untuk menyegarkan diri")
        elif time_period == "pagi":
            activity_tips.append("🌅 Manfaatkan pagi hari untuk olahraga sebelum cuaca terlalu panas")
        elif time_period == "sore":
            activity_tips.append("🌆 Tunggu hingga sore hari untuk aktivitas outdoor")
    
    elif 32 <= temp <= 35:
        # Sangat Panas
        clothing_tips.append("🩳 Pakaian sangat ringan dan longgar, hindari warna gelap")
        clothing_tips.append("🧴 Wajib gunakan sunscreen SPF 30+ jika keluar ruangan")
        warnings.append("🌡️ Suhu sangat panas! Batasi aktivitas outdoor seminimal mungkin")
        warnings.append("💦 PENTING: Minum air putih 3-4 liter per hari untuk mencegah heat stroke")
        warnings.append("🚫 Jangan tinggalkan anak-anak, lansia, atau hewan peliharaan di dalam kendaraan")
        
        activity_tips.append("❄️ Tetap di dalam ruangan ber-AC atau tempat teduh")
        activity_tips.append("🛁 Mandi atau kompres dengan air dingin untuk menurunkan suhu tubuh")
        
        if time_period == "siang":
            warnings.append("⚠️ Risiko heat exhaustion tinggi! Perhatikan gejala seperti pusing dan mual")
    
    else:  # temp > 35
        # Ekstrem Panas
        clothing_tips.append("🆘 Pakaian minimal yang tetap sopan, prioritaskan kesehatan")
        warnings.append("🔥 BAHAYA! Suhu ekstrem dapat menyebabkan heat stroke")
        warnings.append("🚨 Segera cari tempat ber-AC, minum banyak air, dan hindari semua aktivitas outdoor")
        warnings.append("📞 Hubungi layanan medis jika mengalami pusing, mual, atau kesulitan bernapas")
        activity_tips.append("🏥 Jangan keluar rumah kecuali sangat mendesak")
    
    # ========== ANALISIS KELEMBABAN ==========
    if humidity > 85:
        warnings.append("💦 Kelembaban sangat tinggi! Tubuh sulit mendinginkan diri melalui keringat")
        clothing_tips.append("🌬️ Gunakan pakaian berbahan breathable seperti katun atau linen")
        if temp > 28:
            warnings.append("🥵 Kombinasi panas + lembab sangat tidak nyaman, waspadai kelelahan")
    
    elif humidity > 70:
        warnings.append("💧 Kelembaban cukup tinggi, udara terasa gerah dan lengket")
        recommendations.append("🌀 Gunakan kipas angin atau AC untuk sirkulasi udara lebih baik")
    
    elif humidity < 30:
        warnings.append("🏜️ Kelembaban sangat rendah! Gunakan pelembab kulit dan lip balm")
        recommendations.append("💧 Perbanyak minum air untuk menjaga kelembaban tubuh dari dalam")
        warnings.append("👃 Waspada iritasi mata dan hidung kering")
    
    elif humidity < 50:
        recommendations.append("😌 Kelembaban nyaman, tidak terlalu lembab atau kering")
    
    # ========== ANALISIS HUJAN ==========
    if is_stormy:
        warnings.append("⚡ PERINGATAN PETIR! Jauhi pohon tinggi, tiang listrik, dan area terbuka")
        warnings.append("🏠 Segera masuk ke dalam bangunan atau kendaraan tertutup")
        warnings.append("📱 Cabut perangkat elektronik dari colokan untuk mencegah kerusakan")
        activity_tips.append("🚫 Batalkan semua aktivitas outdoor hingga badai berlalu")
        clothing_tips.append("⛔ Jangan gunakan payung logam saat petir")
    
    elif is_heavy_rain:
        warnings.append("🌊 Hujan sangat lebat! Waspadai banjir dan genangan air")
        warnings.append("🚗 Jika berkendara: kurangi kecepatan, nyalakan lampu, dan jaga jarak aman")
        clothing_tips.append("☔ Gunakan jas hujan atau payung besar dan kuat")
        clothing_tips.append("🥾 Sepatu boots atau sandal anti-slip wajib digunakan")
        activity_tips.append("🏡 Lebih baik tunda perjalanan dan tetap di dalam ruangan")
        recommendations.append("📻 Pantau informasi cuaca dan peringatan banjir dari BMKG")
    
    elif is_raining:
        warnings.append("☔ Hujan sedang turun, bawa payung atau jas hujan")
        clothing_tips.append("👟 Gunakan alas kaki anti-slip untuk menghindari terpeleset")
        clothing_tips.append("🎒 Lindungi barang elektronik dengan plastik atau tas waterproof")
        activity_tips.append("☕ Waktu yang tepat untuk bersantai di kafe atau membaca buku di rumah")
        activity_tips.append("🎬 Nikmati waktu indoor dengan menonton film atau bermain board game")
        
        if temp < 25:
            recommendations.append("🍜 Cuaca dingin + hujan = waktu sempurna untuk makanan hangat!")
    
    # ========== ANALISIS ANGIN ==========
    if wind_speed > 15:
        warnings.append("🌪️ Angin sangat kencang! Waspadai benda terbang dan pohon tumbang")
        warnings.append("🚗 Berkendara dengan extra hati-hati, terutama kendaraan tinggi")
        warnings.append("⚠️ Hindari area dengan pohon besar atau bangunan tidak kokoh")
        activity_tips.append("🏠 Amankan barang-barang di luar rumah seperti jemuran dan pot bunga")
    
    elif wind_speed > 10:
        warnings.append("💨 Angin cukup kencang, sulit menggunakan payung")
        warnings.append("🚴 Hati-hati saat bersepeda, angin dapat mempengaruhi keseimbangan")
    
    elif 5 <= wind_speed <= 8:
        if not is_raining and temp < 32:
            recommendations.append("🪁 Angin sempurna untuk bermain layang-layang!")
    
    elif wind_speed < 2:
        if temp > 30:
            recommendations.append("🌀 Udara cukup statis, gunakan kipas untuk sirkulasi udara")
    
    # ========== ANALISIS UV INDEX ==========
    if uv_index >= 11:
        warnings.append("☀️ UV INDEX EKSTREM! Risiko kerusakan kulit sangat tinggi")
        warnings.append("🧴 WAJIB sunscreen SPF 50+ PA++++, aplikasi ulang setiap 2 jam")
        clothing_tips.append("👕 Kenakan pakaian lengan panjang berbahan UV protection")
        clothing_tips.append("🕶️ Kacamata UV protection dan topi lebar wajib digunakan")
        warnings.append("⏰ HINDARI keluar ruangan jam 10 pagi - 4 sore")
        activity_tips.append("🏖️ Jika ke pantai, gunakan payung dan tetap di tempat teduh")
    
    elif uv_index >= 8:
        warnings.append("☀️ UV Index sangat tinggi! Kulit dapat terbakar dalam 15-20 menit")
        warnings.append("🧴 Gunakan sunscreen SPF 50+ dan re-apply setiap 2 jam")
        clothing_tips.append("🧢 Wajib pakai topi dan kacamata anti-UV")
        if time_period == "siang":
            warnings.append("⏰ Batasi aktivitas outdoor antara jam 10 pagi - 3 sore")
            activity_tips.append("🌳 Jika harus keluar, cari tempat teduh atau gunakan payung UV")
    
    elif uv_index >= 6:
        warnings.append("🌞 UV Index tinggi, gunakan sunscreen SPF 30+ minimal")
        clothing_tips.append("🧢 Disarankan pakai topi saat beraktivitas lama di luar")
        recommendations.append("😎 Kacamata hitam membantu melindungi mata dari radiasi UV")
    
    elif uv_index >= 3:
        recommendations.append("🧴 Gunakan sunscreen SPF 15-30 jika berada di luar > 30 menit")
        if is_sunny:
            recommendations.append("☀️ Matahari cukup terik, pertimbangkan perlindungan dasar")
    
    else:  # UV < 3
        recommendations.append("🌥️ UV rendah, risiko paparan sinar UV minimal")
    
    # ========== ANALISIS KABUT ==========
    if is_foggy:
        warnings.append("🌫️ Jarak pandang terbatas karena kabut! Berkendara dengan extra hati-hati")
        warnings.append("🚗 Nyalakan lampu kabut (fog lamp), kurangi kecepatan, jaga jarak")
        activity_tips.append("⏰ Tunda perjalanan jika memungkinkan hingga kabut menipis")
        
        if time_period == "pagi":
            recommendations.append("📸 Kabut pagi menciptakan suasana mistis yang indah untuk fotografi")
    
    # ========== REKOMENDASI BERDASARKAN WAKTU ==========
    if time_period == "pagi":
        if temp < 30 and not is_raining and wind_speed < 10:
            activity_tips.append("🌅 Pagi yang sempurna untuk olahraga outdoor atau meditasi")
            activity_tips.append("🥗 Sarapan sehat di teras atau taman untuk memulai hari")
        
        recommendations.append("☕ Waktu ideal untuk sarapan bergizi dan minum kopi/teh")
        
        if is_sunny and temp < 28:
            activity_tips.append("🧺 Cuaca bagus untuk mencuci dan menjemur pakaian")
    
    elif time_period == "siang":
        if temp > 32:
            activity_tips.append("😴 Pertimbangkan tidur siang sejenak di ruangan ber-AC")
            recommendations.append("🍽️ Makan siang di tempat teduh atau ber-AC")
        else:
            recommendations.append("🍱 Waktu makan siang, pilih makanan bergizi seimbang")
        
        if not is_raining and temp < 30:
            activity_tips.append("🏃‍♂️ Masih bisa untuk olahraga ringan di tempat teduh")
    
    elif time_period == "sore":
        if temp < 33 and not is_raining and not is_stormy:
            activity_tips.append("⚽ Waktu prime untuk olahraga tim atau bermain di taman")
            activity_tips.append("🚶 Cocok untuk jalan sore bersama keluarga atau hewan peliharaan")
        
        if is_sunny:
            recommendations.append("📸 Golden hour untuk fotografi dengan cahaya senja yang indah")
            activity_tips.append("🌆 Nikmati pemandangan sunset dari spot favorit")
        
        recommendations.append("☕ Waktu coffee break atau ngopi sore dengan teman")
    
    else:  # malam
        if temp > 26 and not is_raining:
            recommendations.append("🌃 Cuaca hangat, cocok untuk jalan malam atau kuliner outdoor")
            activity_tips.append("🍽️ Waktu yang tepat untuk makan malam outdoor atau food court")
        
        activity_tips.append("📺 Waktu berkualitas dengan keluarga di rumah")
        recommendations.append("💤 Atur suhu kamar tidur 23-25°C untuk tidur optimal")
        
        if temp < 20:
            recommendations.append("🛁 Mandi air hangat sebelum tidur untuk relaksasi")
    
    # ========== REKOMENDASI KONDISI IDEAL ==========
    if 23 <= temp <= 28 and 40 <= humidity <= 65 and wind_speed < 8 and not is_raining and uv_index < 7:
        recommendations.append("✨ CUACA SEMPURNA! Kondisi ideal untuk segala aktivitas outdoor")
        activity_tips.append("🎉 Waktu terbaik untuk piknik, gathering, atau event outdoor")
        
        if time_period in ["pagi", "sore"]:
            activity_tips.append("📸 Kondisi lighting sempurna untuk foto pre-wedding atau photoshoot")
    
    # ========== TIPS KESEHATAN UMUM ==========
    if temp > 30 or is_raining or uv_index > 6:
        recommendations.append("💧 Jaga hidrasi: minum air putih 8-12 gelas per hari")
    
    if temp < 20 or is_raining:
        recommendations.append("🤧 Jaga daya tahan tubuh dengan istirahat cukup dan vitamin C")
    
    # ========== TIPS KHUSUS UNTUK KELOMPOK RENTAN ==========
    if temp > 33 or temp < 18 or is_heavy_rain or is_stormy:
        warnings.append("👶 Perhatian ekstra untuk anak-anak, lansia, dan ibu hamil")
    
    # Pastikan ada minimal satu item di setiap kategori
    if not recommendations:
        recommendations.append("🌍 Selalu periksa kondisi cuaca sebelum beraktivitas")
    
    if not warnings:
        recommendations.append("✅ Tidak ada peringatan khusus, cuaca cukup kondusif")
    
    if not clothing_tips:
        clothing_tips.append("👕 Sesuaikan pakaian dengan aktivitas dan kenyamanan Anda")
    
    if not activity_tips:
        activity_tips.append("🏃 Rencanakan aktivitas sesuai kondisi cuaca dan kesehatan Anda")
    
    return {
        'recommendations': recommendations,
        'warnings': warnings,
        'clothing_tips': clothing_tips,
        'activity_tips': activity_tips,
        'time_period': time_period
    }