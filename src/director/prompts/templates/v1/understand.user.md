## User idea
{{ idea }}

## Context
- Platform: {{ platform }}
- Target video model: {{ model_name }}
- Requested duration: {{ duration_hint or "not specified" }}
- Style hint: {{ style_hint or "none" }}
- Voiceover language (if any): {{ language }}

## Assets supplied by the user
{% if assets %}
{% for a in assets %}
- id={{ a.id }} | {{ a.kind }} | role={{ a.role }} | label={{ a.label or "-" }} | {{ a.description or "no description" }}
{% endfor %}
{% else %}
None.
{% endif %}

Produce the creative brief.
