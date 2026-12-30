from app.database.models import Project, Story

OPERATIONS = {
    "premise": "Write a focused cinematic story premise.",
    "outline": "Create a chapter-ready plot outline with cause-and-effect continuity.",
    "continue": "Continue the story without contradicting established facts.",
    "rewrite": "Rewrite the supplied material according to the instruction.",
    "expand": "Expand the material with meaningful action, sensory detail, and character motivation.",
    "shorten": "Shorten the material while preserving essential plot and character beats.",
    "dialogue": "Improve dialogue, subtext, and distinct character voices.",
    "pacing": "Improve pacing and escalation without changing canon.",
    "tone": "Adjust tone according to the instruction while preserving events.",
    "continuity": "Identify continuity contradictions. Return a concise report, not a rewritten story.",
}

def story_prompt(project: Project, story: Story, operation: str, instruction: str, canon: list[str]) -> str:
    canon_text = "\n".join(f"- {fact}" for fact in canon) or "- No canon facts recorded."
    brief = f"\nProduction brief:\n{project.creative_brief.prompt}\n" if project.creative_brief else ""
    return f"""You are StoryForge's story editor. {OPERATIONS[operation]}
Project genre: {project.genre}
Target audience: {project.target_audience}
Language: {project.language}
{brief}
User instruction: {instruction or 'Use best editorial judgment.'}
Locked and recorded canon:
{canon_text}

Title: {story.title}
Premise: {story.premise}
Outline: {story.outline}
Current story:
{story.content}

Return only the requested result. Do not claim facts not supported by the project context."""
