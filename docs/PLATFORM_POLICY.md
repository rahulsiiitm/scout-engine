# Platform policy review

Reviewed 2026-10-29. This is a conservative operational summary, not legal advice. Site terms can change; re-review before any live use. No host is auto-allowed.

| Platform | Source reviewed | Summary | V4 status |
|---|---|---|---|
| Greenhouse candidate service | [MyGreenhouse User Agreement](https://my.greenhouse.io/users/agreement) | Clause 3(z) prohibits automated means (including robots/crawlers or similar processes) to access or use MyGreenhouse. It also describes broad use/sharing rights for submitted user content. This agreement is specific to MyGreenhouse; it does not conclusively establish terms for every employer-hosted Greenhouse form. | `blocked` for V4 browser automation while scope/permission remains unresolved. Manual application remains available outside V4. |
| Lever | [Lever Terms of Service](https://heylever.com/terms/) | The reviewed heylever.com terms prohibit bots and automated devices/processes accessing or collecting information from the covered services. The document's application to employer-hosted `jobs.lever.co` forms is not established here. | `blocked` pending candidate-specific terms and permission basis. |
| Ashby | [Ashby Customer Terms](https://www.ashbyhq.com/resources/terms) | The reviewed document is a customer agreement governing employer use of the ATS; it does not clearly grant candidates permission to automate interactions with employer-hosted application pages. | `blocked` until candidate-facing terms and permitted use are established. |

All three adapters may run against local fixtures only. `open_form` enforces the registry before production navigation; production unknown hosts default to `blocked`. The browser layer blocks non-GET/HEAD requests; POST is permitted only for loopback fixture tests. A platform being an ATS provider does not itself grant permission to automate a particular employer's form. Any future policy change requires fresh terms review and user configuration; this project will not set `auto_allowed`.

