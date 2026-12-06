## Original creative request (data)
{{ request_data | tojson }}

## Creative brief (data)
{{ brief_json }}

## Resolved production constraints
- Total duration: {{ total_duration }} seconds
- Shot duration: {{ min_shot }} to {{ max_shot }} seconds
- Shot count: {{ min_shots }} to {{ max_shots }}
- Aspect ratio: {{ aspect_ratio }}
- Platform: {{ platform }}
- Audio enabled: {{ generate_audio }}
- Voiceover language: {{ language }}

## Selected creative playbook and model guidance (internal baseline)
{{ intelligence | tojson }}

Produce the treatment.
