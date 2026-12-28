import json
from pathlib import Path
from urllib.parse import urlencode

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.urls import reverse
from django.utils.translation import get_language
from django.utils.translation import gettext as _


def uses_ink_errors(request):
    return (settings.LHPOJ_INK_ENABLED and not getattr(request, 'in_contest', False) and
            not getattr(request, 'official_contest_mode', settings.VNOJ_OFFICIAL_CONTEST_MODE))


def error_stylesheets():
    try:
        config = settings.DJANGO_VITE['ink']
        manifest = json.loads(Path(config['manifest_path']).read_text(encoding='utf-8'))
        return [static(f"{config['static_url_prefix']}/{path}") for path in manifest['src/main.ts']['css']]
    except (OSError, KeyError, TypeError, ValueError):
        return []


def render_error(request, status, title, message):
    home = (_('Home'), reverse('home'))
    profile = getattr(request, 'profile', None)
    primary = home
    if status == 500:
        secondary = (_('Judge status'), reverse('status_all'))
    elif status == 403 and profile is None:
        primary = (_('Log in'), reverse('auth_login') + '?' + urlencode({'next': request.path}))
        secondary = home
    else:
        secondary = (_('Problem list'), reverse('problem_list'))

    theme = getattr(profile, 'site_theme', request.COOKIES.get(settings.SITE_THEME_COOKIE_NAME))
    # Use Django's template engine without request context processors or the shared Jinja bytecode cache.
    html = render_to_string('error.html', {
        'code': status,
        'title': title,
        'message': message,
        'language': get_language() or settings.LANGUAGE_CODE,
        'theme': theme if theme in ('light', 'dark') else 'auto',
        'site_name': settings.SITE_NAME,
        'site_long_name': settings.SITE_LONG_NAME,
        'home_url': home[1],
        'primary': primary,
        'secondary': secondary,
        'stylesheets': error_stylesheets(),
    }, using='django')
    return HttpResponse(html, status=status, headers={'Cache-Control': 'private, no-store'})


def error404(request, exception=None):
    if uses_ink_errors(request):
        return render_error(request, 404, _('Page not found'),
                            _('The page may have moved, or the address may be incorrect.'))
    return render(request, 'generic-message.html', {
        'title': _('404 error'),
        'message': _('Could not find page "%s"') % request.path,
    }, status=404)


def error403(request, exception=None):
    if uses_ink_errors(request):
        return render_error(request, 403, _('Access denied'),
                            _('You do not have permission to view this page.'))
    return render(request, 'generic-message.html', {
        'title': _('403 error'),
        'message': _('No permission for "%s"') % request.path,
    }, status=403)


def error500(request):
    return render_error(request, 500, _('Something went wrong'),
                        _('The site could not finish this request. Please try again in a moment.'))
