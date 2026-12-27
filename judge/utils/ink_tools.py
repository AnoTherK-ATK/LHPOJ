from django.forms import DateTimeInput, Textarea

from judge.utils.views import InkTemplateMixin
from judge.widgets import MartorWidget


def use_native_editors(form, *, keep_martor=False):
    for field in form.fields.values():
        if isinstance(field.widget, MartorWidget) and not keep_martor:
            field.widget = Textarea(attrs=field.widget.attrs | {'rows': 9})
        elif isinstance(field.widget, DateTimeInput) and field.widget.attrs.get('class') == 'datetimefield':
            field.widget.input_type = 'datetime-local'
            field.widget.format = '%Y-%m-%dT%H:%M:%S'
            field.widget.attrs['step'] = 1
    return form


class InkToolFormMixin(InkTemplateMixin):
    ink_template_name = 'ink/tools/form.html'
    ink_formsets = ()
    ink_martor_editors = False

    def uses_ink(self):
        return self.request.GET.get('ui') != 'classic' and super().uses_ink()

    def render_to_response(self, context, **response_kwargs):
        if self.uses_ink():
            context['ink_martor_editors'] = self.ink_martor_editors
            if 'form' in context:
                use_native_editors(context['form'], keep_martor=self.ink_martor_editors)
            context['tool_formsets'] = []
            for key, title, allow_more in self.ink_formsets:
                formset = context[key]
                for form in formset:
                    use_native_editors(form, keep_martor=self.ink_martor_editors)
                template_form = (use_native_editors(formset.empty_form, keep_martor=self.ink_martor_editors)
                                 if allow_more else None)
                context['tool_formsets'].append((title, formset, template_form))
        return super().render_to_response(context, **response_kwargs)
