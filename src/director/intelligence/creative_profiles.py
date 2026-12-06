"""Small, curated directing playbooks. These are creative heuristics, not model guarantees."""
from director.domain.creative import ContentType

PLAYBOOKS: dict[ContentType, str] = {
    ContentType.GENERAL: "Choose a visual approach suited to the intent. Prefer motivated motion and clear composition.",
    ContentType.PRODUCT_COMMERCIAL: (
        "Preserve supplied packaging, geometry and materials. Choose a product reveal, sensory detail "
        "or demonstration according to the selling proposition. Use motivated light and readable composition."
    ),
    ContentType.UGC: (
        "Use relatable performance, conversational pacing and plausible phone-camera framing. "
        "Avoid polished commercial aesthetics unless requested. Do not invent testimonials or product claims."
    ),
    ContentType.CINEMATIC: (
        "Build meaningful visual beats, motivated camera movement and spatial continuity. "
        "Use composition, light and performance to communicate emotion rather than decorative adjectives."
    ),
    ContentType.FASHION: (
        "Preserve wardrobe, styling and silhouette. Direct fabric motion and performance deliberately; "
        "choose editorial framing or natural movement according to the brief."
    ),
    ContentType.ANIMATION: (
        "Maintain character design, scale, visual medium and world rules. Use clear poses and "
        "readable action timing appropriate to the chosen animation style."
    ),
    ContentType.DOCUMENTARY: (
        "Favor credible observation and clear factual framing. Avoid inventing events or claims. "
        "Use restrained camera direction and natural visual progression."
    ),
}
