## Creative brief
{{ brief_json }}

## Production constraints
- Total runtime: exactly {{ total_duration }} seconds
- Each shot lasts between {{ min_shot }} and {{ max_shot }} seconds
- Number of shots: between {{ min_shots }} and {{ max_shots }}
- Aspect ratio: {{ aspect_ratio }} (platform: {{ platform }})
- Audio: {{ "enabled - include audio and voiceover direction" if generate_audio else "disabled - leave audio and voiceover empty" }}
- Voiceover language: {{ language }}
{% if style_hint %}
- Requested style: {{ style_hint }}
{% endif %}

## Available assets
{% if assets %}
{% for a in assets %}
- id={{ a.id }} | {{ a.kind }} | role={{ a.role }} | label={{ a.label or "-" }} | {{ a.description or "no description" }}
{% endfor %}
{% else %}
None. Describe all subjects in text.
{% endif %}

Produce the treatment.
