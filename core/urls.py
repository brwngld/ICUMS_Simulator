from django.urls import path

from . import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("robots.txt", views.robots_txt, name="robots-txt"),
    path("sitemap.xml", views.sitemap_xml, name="sitemap-xml"),
    path("programmes/", views.my_programmes, name="my-programmes"),
    path("orientation/", views.orientation, name="orientation"),
]
