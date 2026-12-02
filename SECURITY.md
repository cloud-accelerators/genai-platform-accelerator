# Security policy

This file says how to report a security vulnerability in the GenAI Platform Accelerator. For how the platform is secured, what it relies on your AWS Landing Zone for, and the gaps it has today, see [Security](docs/security.md).

## Versions

The accelerator is before version 1.0. Security fixes go into the next release from `main`, not into older releases, so upgrade to the latest release to get one. The [changelog](CHANGELOG.md) lists every release.

## Reporting a vulnerability

**Please don't report a vulnerability in a public issue or discussion.** Report it privately through GitHub instead: on the repository's **Security** tab, choose **Report a vulnerability** ([open a report](../../security/advisories/new)). Only the maintainers can see it.

It helps to include:

- what the vulnerability is, and what an attacker could do with it
- where it is: the file, stack, Lambda or API endpoint
- how to reproduce it, step by step
- the release or commit, and the settings that matter, such as `authMode`, `networkMode` and `serviceNetwork`

Options that haven't been deployed and system-tested, such as the private network modes and the `oidc`, `iam` and `api-key` auth modes, are the likeliest to have gaps, so reports about them are especially welcome (issues labelled [untested-path](../../issues?q=is%3Aissue+is%3Aopen+label%3Auntested-path)).

Don't include real personal data, credentials or anything else secret. If you need to show a token or a key, make one up or redact it.

## What to expect

The accelerator is open source under the [Apache License 2.0](LICENSE), provided "as is", without warranties or support. There are no service levels for security reports: every report is read and handled on a best-effort basis. When a report is confirmed, the aim is:

- an assessment, and either a fix or an explanation of why it isn't a vulnerability
- a fix in a release, with a GitHub security advisory and a changelog entry once it's out, crediting you unless you'd rather not be named

Please keep the problem private until a fix is released, or for a reasonable time if one isn't: the usual 90 days is a good guide.

## Scope

**In scope:** the code in this repository, that is the five platform stacks, their Lambdas, the Strands agent container and the scripts. The example stacks and example frontends are in scope where a weakness would carry over to someone copying them.

**Out of scope:**

- vulnerabilities in AWS services themselves: report those to AWS through [AWS vulnerability reporting](https://aws.amazon.com/security/vulnerability-reporting/)
- the configuration of a particular deployment, such as an over-permissive VPC or a weak identity provider setup
- limitations that [Security](docs/security.md) already lists as gaps, unless you've found a way to exploit one that it doesn't describe
- the example stacks' made-up data, which is fake on purpose
