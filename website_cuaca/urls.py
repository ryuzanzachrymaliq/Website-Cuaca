from django.contrib import admin
from django.urls import path
from . import views

urlpatterns = [
    path('admin/', admin.site.urls),
    
    # Halaman utama
    path('', views.home, name='home'),
    
    # Halaman menu
    path('about/', views.about, name='about'),
    path('gallery/', views.gallery, name='gallery'),
    path('feedback/', views.feedback, name='feedback'),
    path('cuaca/', views.cuaca, name='cuaca'),
    
    # API endpoint untuk cuaca
    path('api/weather/', views.get_weather, name='get_weather'),
]