cat >patches/custom-frontend.patch <<'EOF'
diff --git a/packages/frontend/src/ProjectGlyph.tsx b/packages/frontend/src/ProjectGlyph.tsx
index 2e765a1..1ca4b9a 100644
--- a/packages/frontend/src/ProjectGlyph.tsx
+++ b/packages/frontend/src/ProjectGlyph.tsx
@@ -3,3 +3,3 @@
 export function ProjectGlyph({ project }: { project: Project }) {
-  return <Icon name={project.icon} className="size-4" />;
+  return <Icon name={project.icon} className="size-4 text-violet-600" />;
 }
EOF
chmod +x scripts/check-patch.sh
./scripts/check-patch.sh
echo 'Updated only the patch and verified it against the current upstream fixture.'
