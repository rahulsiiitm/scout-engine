# Security

## Supported version
Only the latest `main` branch is maintained.

## Reporting a vulnerability
**Do not post details in a public issue.**

Use **Security → Report a vulnerability** on this repository if the option is shown. If it is not, open an issue that
only asks for a private contact, with no technical details.

Please include what is affected, how to reproduce it and what an attacker could do. This is a volunteer project, so
there is no guaranteed response time.

## Areas of particular interest
- The crawler reaching private or local network addresses
- Text from job postings causing unwanted behaviour in generated pages or workflows
- Secrets such as `SCOUT_PROFILE` or tokens appearing in logs or committed files
- Workflow changes that give a pull request write access
