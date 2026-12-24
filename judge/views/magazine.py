from django.views.generic import TemplateView

from judge.utils.views import InkTemplateMixin, TitleMixin


class MagazinePage(InkTemplateMixin, TitleMixin, TemplateView):
    ink_template_name = 'ink/community/magazine.html'
    title = 'VNOI Magazine 2025'
    template_name = 'magazine.html'
