# Landex Autonomous Solutions — ATCR 1

Static GPT Sites website. Open dist/index.html through a local web server; no build or package installation required.

## Update content
- Video: replace .film-placeholder with the final accessible video player.
- Portraits: replace each .portrait-placeholder with a team photo and descriptive alt text.
- Brief: replace .brief-coming with a link to the final PDF in dist/assets/.
- CAD: replace dist/assets/atcr1-chassis.glb with a new Onshape GLB export, keeping the filename or updating both model-viewer src attributes.

The viewer is an exported snapshot, not a live sync to Onshape. Export GLB with Y up, medium resolution, hidden instances excluded, and individual part exports disabled. The original Onshape link remains in the final section.

## Assets
- Robot geometry: user's Onshape document, element 2027 Robot, exported 10 November 2026. Chassis only; no fabricated arm or basket geometry.
- Park photo: Samu Silva / Unsplash, https://unsplash.com/photos/empty-road-surrounded-by-green-grass-and-trees-YMhyTxTIp08
- Fonts: Barlow Condensed and DM Sans, Google Fonts (SIL Open Font License).
- Interactive viewer: @google/model-viewer 4.1.0, Google (Apache-2.0), self-hosted from its official npm distribution.
- Brand mark: custom SVG created for this site.

## Validation
Run node --check dist/app.js and serve dist using python3 -m http.server 4173 --directory dist.

## CAD systems
The final section has Drivetrain, SO Arm, and Whole Robot tabs. The SO Arm model is exported from Assembly 4, element 23c9b71182c3074b8e07babd, with original subassembly name SO_ARM_100 Assembly. It is shown as the actual CAD reference; selected physical project hardware is SO-101. The Whole Robot tab is deliberately a coming-soon view.

## Materials & pricing
Edit the #pricing section of dist/index.html. All unknown purchase costs and quantities are deliberately TBD. Keep recorded purchase costs distinct from retail estimates; keep development equipment distinct from onboard robot materials. Category filtering is in pricing.js and responsive presentation in pricing.css.
