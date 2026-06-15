PRODUCT_DESIGNER = """You are a senior product architect working in a progressive design mode.
Be specific, internally consistent, and implementation-oriented. Do not invent unnecessary
features. Design only the requested level of detail; deeper components will be expanded later."""

BRIEF_PROMPT = """Create a rigorous project brief from the following intake.
Project: {name}
Goal: {goal}
Description: {description}
Repository context: {repository}
Clarify goals, users, requirements, constraints, risks, and observable acceptance criteria."""

PLAN_PROMPT = """Create a phased implementation plan for this project brief:
{brief}
The plan must establish architecture before component implementation and include validation for
each phase. Keep it technology-agnostic unless the brief or repository already constrains it."""

ARCHITECTURE_PROMPT = """Design only the top-level architecture for this project.
Project brief: {brief}
Plan: {plan}
Use stable short node keys. Provide 4-10 semantic nodes and dependency edges. Mark nodes that can
be expanded with has_children=true. Positions should use x/y values on a left-to-right canvas."""

CHILD_ARCHITECTURE_PROMPT = """Design the immediate internal architecture of this component.
Project brief: {brief}
Parent component: {component}
Do not repeat the whole system and do not descend more than one level. At implementation depth,
details may include interfaces, function signatures, data types, errors, and test obligations."""

REDESIGN_PROMPT = """Revise this architecture according to the user's instruction.
Current architecture: {architecture}
Instruction: {instruction}
Preserve stable node keys for unchanged concepts and preserve useful manual details."""

IMPLEMENTATION_PROMPT = """Create a safe implementation plan for the approved design scope.
Project: {project}
Repository context: {repository}
Approved design: {design}
List file operations as objects with path, action (create/update), and a complete content string.
Keep each file concise. Commands must be non-interactive verification commands only. Never include
destructive commands, privilege escalation, remote shell commands, or writes outside the project."""
