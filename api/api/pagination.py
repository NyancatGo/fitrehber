from rest_framework.pagination import PageNumberPagination


class OptionalPageNumberPagination(PageNumberPagination):
    """Yalnızca ?page parametresi gönderildiğinde sayfalama uygular.

    page parametresi yoksa paginate_queryset None döner ve ListAPIView
    eski davranışı koruyarak tüm listeyi dized JSON dizisi olarak verir.
    Bu sayede mevcut istemciler kırılmadan sayfalama opsiyonel kalır.
    """

    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 50

    def paginate_queryset(self, queryset, request, view=None):
        if 'page' not in request.query_params:
            return None
        return super().paginate_queryset(queryset, request, view)
