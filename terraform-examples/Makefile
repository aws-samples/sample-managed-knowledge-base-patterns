EXAMPLES := s3-quickstart sharepoint-acl multi-source

.PHONY: check fmt validate

# Offline checks. Needs Terraform, but no AWS credentials.
check: fmt validate

fmt:
	terraform fmt -check -recursive

validate:
	@for ex in $(EXAMPLES); do \
		echo "== $$ex"; \
		terraform -chdir=examples/$$ex init -backend=false -input=false >/dev/null || exit 1; \
		terraform -chdir=examples/$$ex validate || exit 1; \
	done
