# Independent review findings

1. `canViewProject` throws for an anonymous visitor because `member` is null.
2. Public projects cannot be viewed without a project membership.
3. Archived projects remain visible, including when their visibility is public.
