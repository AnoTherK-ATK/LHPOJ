from django.conf import settings
from jinja2 import pass_context
from markupsafe import Markup

from judge.utils.views import ink_enabled
from . import registry


@registry.function
def ink_assets():
    from django_vite.templatetags.django_vite import vite_asset, vite_hmr_client

    tags = [vite_asset('src/main.ts', app='ink')]
    if settings.DJANGO_VITE['ink']['dev_mode']:
        tags.insert(0, vite_hmr_client(app='ink'))
    return Markup('\n'.join(tags))


@registry.function
@pass_context
def ink_flatpage(context):
    request = context.get('request')
    return request is not None and ink_enabled(request, 'flatpage')
