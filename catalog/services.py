import re

from django.db.models import Q

from .models import Vehicle


def search_vehicles(query, limit=80):
    return search_vehicles_queryset(query)[:limit]


def search_vehicles_queryset(query):
    terms = [term for term in re.split(r'\s+', query) if term]
    vehicles = Vehicle.objects.all()
    for term in terms:
        vehicles = vehicles.filter(
            Q(brand__icontains=term)
            | Q(model__icontains=term)
            | Q(version__icontains=term)
            | Q(year__icontains=term)
            | Q(engine__icontains=term)
            | Q(fuel__icontains=term)
            | Q(fipe_code__icontains=term)
        )
    return vehicles
