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
- Brand mark: custom SVG created for this site.

## Validation
Run node --check dist/app.js and serve dist using python3 -m http.server 4173 --directory dist.

## CAD systems
The CAD section has Drivetrain, Full Robot, and SO Arm tabs based on Onshape Assembly 5. Wheels and the six arm joints can be posed with controls below the model. To drag a part, select it and activate **Drag selected part**. Choose **Orbit** to return to camera movement. **Reset pose** restores the assembly export pose.

Regenerate the web assets from matching exports:

```sh
python3 scripts/build-cad-models.py assembly.glb path/to/assembly.urdf dist/assets
```

The arm controls use the assembly's revolute joint axes and pivots. The website uses demonstration angle ranges and a grouped wheel control. The Onshape link opens the editable source assembly. The CAD reference retains the SO_ARM_100 name, and the selected project hardware is SO-101.

## Materials & pricing
Edit the #pricing section of dist/index.html. All unknown purchase costs and quantities are deliberately TBD. Keep recorded purchase costs distinct from retail estimates; keep development equipment distinct from onboard robot materials. Category filtering is in pricing.js and responsive presentation in pricing.css.
