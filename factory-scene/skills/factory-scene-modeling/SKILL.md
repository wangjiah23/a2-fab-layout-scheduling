---
name: factory-scene-modeling
description: Build or revise a large industrial facility, warehouse, manufacturing plant, or cleanroom as an editable Blender scene with a data-driven layout. Use for standards and photo research, finding or refining equipment assets through Blender MCP, and rendering new layouts from planning or solver outputs.
---

# Data-driven industrial facility modeling

Deliver an editable scene, portable assets, a source register, and a reproducible entry point for rendering alternative layouts. Choose the equipment, standards, and data adapters for the facility at hand.

## 0. Set up the tools and collect inputs

- Install Blender and a compatible Blender MCP integration using their upstream instructions. Verify the connection by reading the scene and capturing a viewport image. Record the working versions and save a copy of any existing project before editing. Use the matching Blender CLI for batch builds.
- Ask for the facility geometry, equipment inventory, and applicable standards. The equipment, port, address-node, and track tables in SMAT2022 are one example. Establish units, axes, origin, machine positions and dimensions, and equipment families. Collect bay boundaries, floors, columns, loading interfaces, service areas, aisles, safety zones, and ceilings where relevant.
- Spot-check known anchors. Distinguish center from corner coordinates, equipment footprint from enclosure size, and machine orientation from port direction. Record missing fields and approximation limits. Resolve unknowns that could materially change the layout against source records or with the user.

## 1. Research standards and collect photographs

- Find current standards for the jurisdiction, industry, and facility type. Consult the original dataset documentation, manufacturer installation drawings, and site records. Record source, edition, clause, or page. Express applicable clearances, service access, port heights, and exclusion zones as data checks. Label engineering constraints and visualization assumptions separately.
- Group photographs by facility overview, building services, equipment family, material handling, and interfaces. Prioritize front, side, rear, operator controls, loading ports, and service access. Record publisher, URL, view, visible features, dimensional evidence, and license. Distinguish the exact model from a comparable machine, and site photographs from promotional images or CAD drawings. Deduplicate the originals by content hash.

## 2. Find assets and retain blockouts

- Search SimReady, institutional digital-twin collections, OEM CAD libraries, and public 3D repositories. Check each asset's modification and redistribution terms, attribution, revision, scale, textures, and external dependencies. Retain the provenance. Keep assets with unconfirmed redistribution rights in the local resource library.
- Prefer editable source models with the correct process function and installation geometry. Where a detailed model is unavailable, use a low-poly model, a blockout, or a close process proxy. Fit the envelope, loading face, and service orientation. If necessary, build a blockout from the available measurements. Keep the initial blockouts and upstream assets for comparison and rollback.

## 3. Refine and verify in Blender with MCP

- Start with one machine. Verify its proportions, envelope, and port placement, then add visible mechanical details using photographs taken from matching angles. Prioritize real structures such as recessed compartments, panel seams, fasteners, beveled sheet metal, viewports, utility connections, and loading hardware.
- Standardize meters, local axes, the ground anchor, front orientation, and interface anchors. Retain editable Blender sources and export GLB or dependency-complete USD when needed. Reimport exports to verify dimensions, orientation, materials, and anchors. Verify collisions and dynamics in the intended engine when those capabilities are required.
- Build one representative station and a complete bay or zone before expanding. Capture blockout and refined models from the same camera. Inspect transparent enclosures, docking, aisle and maintenance access, and accidental intersections. When expanding, validate the building and service modules in other bay types. Track which zones have detailed architecture and which have overview geometry.

## 4. Generate layouts from data

- Keep facility geometry and equipment assignments in separate inputs. The geometry defines stable slot IDs, centers, envelopes, orientations, asset mappings, and any fixed facilities, tracks, or ports. The assignment specifies a complete one-to-one mapping from equipment IDs to target slots. Use a new geometry input for a different facility and a new assignment for a rearrangement within the same facility.
- Instance assets from the library using each target slot's pose, footprint, and connection points. Derive scene bounds and cameras from the data. Check units, unknown assets, duplicate or missing placements, fixed installations, and track topology. Update labels and interface animations when equipment changes. Hide demonstrations whose verified docking configuration no longer matches.
- Run the same entry point on the baseline, an actual solver assignment, and a second scene with a different size or geometry. Reopen the Blender files and verify machine IDs, coordinates, dimensions, ports, and tracks. Keep an overview and a readable operator-side view. State the level of architectural detail for each demonstrated area.
- Organize blockouts, finished assets, photo sources, scene inputs, and build code together. Use a short HTML page to show data and standards, photographs and blockouts, before-and-after models, and layout replacement. Retain what is needed to rebuild or demonstrate the work. Label proxies and inferred geometry.

## Reference entry points

- [Download Blender](https://www.blender.org/download/) and follow the [MCP for Blender upstream instructions](https://github.com/ahujasid/mcp-for-blender).
- Search [SimReady Central](https://docs.omniverse.nvidia.com/simready/latest/simready-central.html).
- For a sample dataset, see [SMAT2022](https://github.com/kwoo-lee/SMAT2022).
- When using this skill from the project repository, see the [layout input format](../../docs/layout-format.md) and the [starter scene](../../examples/starter/scene.json).
