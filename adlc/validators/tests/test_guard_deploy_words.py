"""B181: GRD-002 refused `git commit -m "... Helm alias chart ... production ..."` as a production deploy."""
import pytest

from adlc.guard import classify_shell


@pytest.mark.parametrize("cmd", [
    'git commit -s -m "Helm alias chart and CI updates for the production chart"',
    "git commit -s -m 'kubectl docs: how prod is wired'",
    "helm template admin ./helm/admin-service -f values-live-example.yaml",
    "helm lint ./helm/admin-service",
])
def test_words_in_a_message_or_a_read_only_helm_call_are_not_a_deploy(cmd):
    assert classify_shell(cmd) != "deny_prod"


@pytest.mark.parametrize("cmd", [
    "helm upgrade --install admin ./chart -n prod",
    "kubectl apply -f deploy.yaml --context production",
    "kubectl -n live rollout restart deploy/admin",
    'helm upgrade admin ./chart --kube-context "prod"',
    "cd x && helm install admin ./chart --namespace production",
])
def test_a_real_production_deploy_is_still_refused(cmd):
    assert classify_shell(cmd) == "deny_prod"
