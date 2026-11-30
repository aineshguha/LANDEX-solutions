# Landex Autonomous Solutions — ATCR 1

Static GPT Sites website. Open dist/index.html through a local web server; no build or package installation required.

## Update content
- Video: replace .film-placeholder with the final accessible video player.
- Portraits: replace each .portrait-placeholder with a team photo and descriptive alt text.
- Brief: replace .brief-coming with a link to the final PDF in dist/assets/.
- CAD: export Assembly 5 as a GLB for the neutral geometry and as URDF for its joint frames. Regenerate the three viewer assets with the CAD builder below.

The viewer uses a local assembly export. For the neutral reference, export the complete assembly as GLB at Medium resolution with Y up. Deselect hidden instances and separate files. Export the same assembly as URDF, then extract the archive.

## Assets
- Robot geometry: user's Onshape document, element 2027 Robot, exported 10 November 2026. Chassis only; no fabricated arm or basket geometry.
- Park photo: Samu Silva / Unsplash, https://unsplash.com/photos/empty-road-surrounded-by-green-grass-and-trees-YMhyTxTIp08
- Fonts: Barlow Condensed and DM Sans, Google Fonts (SIL Open Font License).
- Interactive viewer: @google/model-viewer 4.1.0, Google (Apache-2.0), self-hosted from its official npm distribution.
- Control board: Mango Control Hub Rev F, exported from EasyEDA Pro as STEP on 30 November 2026 and converted with scripts/build-control-board.py.
- Brand mark: custom SVG created for this site.

## Design
The site uses one bright theme. Colours, radii and fonts are CSS variables at the top of dist/styles.css (`:root`); change them there and every section follows. Body text is 16–17px and no visible label is smaller than 12px. Keep it that way so the page stays readable for judges.

- dist/styles.css: theme, header, hero and the page sections.
- dist/pricing.css: materials table, including the stacked mobile layout.
- dist/cad.css and dist/cad-motion.css: the Explore viewer and its motion controls.
- dist/electrical.css: the Electronics board viewer and parts list.

Stylesheets and scripts are linked with a `?v=` tag in dist/index.html. Change the tag when you edit a file so returning visitors get the new version.

## Validation
Run node --check dist/app.js, then the interaction tests:

```sh
node --test qa-agent/tests/*.mjs
```

Serve dist using python3 -m http.server 4173 --directory dist.

## CAD systems
The CAD section has Drivetrain, Full Robot, and SO Arm tabs based on Onshape Assembly 5. Wheels and the six arm joints can be posed with controls below the model. To drag a part, select it and activate **Drag selected part**. Choose **Orbit** to return to camera movement. **Reset pose** restores the assembly export pose.

Regenerate the web assets from matching exports:

```sh
python3 scripts/build-cad-models.py assembly.glb path/to/assembly.urdf dist/assets
```

The arm controls use the assembly's revolute joint axes and pivots. The website uses demonstration angle ranges and a grouped wheel control. The Onshape link opens the editable source assembly. The CAD reference retains the SO_ARM_100 name, and the selected project hardware is SO-101.

## Electronics (Mango Control Hub)
The #electrical section shows the control board as a 3D model with a numbered list of component groups. Selecting a number highlights that group on the board and moves the camera to it.

- Copy: edit the list items in the #electrical section of dist/index.html. Each `<li data-part="...">` must keep its `data-part` id, which links it to the model.
- Draft markers: descriptions inferred from the board model carry a `<span class="draft-chip">To confirm</span>`. Remove a chip once the designer confirms the text, and remove the `.draft-note` paragraph when none are left.
- Behaviour and styles: dist/electrical.js and dist/electrical.css.

Regenerate the model after a board revision. Export the board from EasyEDA Pro as STEP, then:

```sh
pip install cascadio numpy
python3 scripts/build-control-board.py Mango_Control_Hub.step dist/assets
```

This writes dist/assets/mango-control-board.glb and control-board.json. The component groups are the `GROUPS` table at the top of the script, keyed by designator (U1, CN3, F7). The script stops with an error if a listed designator is missing from the new export. The STEP export has no copper or silkscreen, so the model shows the bare board and components.

## Materials & pricing
Edit the #pricing section of dist/index.html. All unknown purchase costs and quantities are deliberately TBD. Keep recorded purchase costs distinct from retail estimates; keep development equipment distinct from onboard robot materials. Category filtering is in pricing.js and responsive presentation in pricing.css.
