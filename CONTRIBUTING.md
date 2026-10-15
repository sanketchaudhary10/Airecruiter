# Contributing

- dev is the shared development and integration branch.
- Direct pushes to dev are permitted during the POC development.
- Feature branches and pull requests can be used for larger changes.
- Review changes before pushing and confirm backend CI passes afterward.
- akash is reserved for team-approved releases.
- Promote releases through a dev → akash pull request using a merge commit.
- Merge production hotfixes back into dev.
- Coordinate shared database migrations separately.
- Never commit credentials, secrets, or personal data.