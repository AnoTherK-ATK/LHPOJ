from django.urls import path

from examintegrity import assisted_views, bundle_views, candidate_confirmation_views, candidate_review_views, \
    print_job_views, print_views, selection_views

app_name = 'examintegrity'

urlpatterns = [
    path('seals', print_views.print_artifacts, name='print_artifacts'),
    path('print-jobs/preview', print_views.preview_print_job, name='preview_print_job'),
    path('print-jobs', print_job_views.print_jobs, name='create_print_job'),
    path('print-jobs/<uuid:job_id>', print_job_views.print_job_detail, name='print_job_detail'),
    path('print-jobs/<uuid:job_id>/reprint-preview', print_views.preview_reprint_job, name='preview_reprint_job'),
    path('print-jobs/<uuid:job_id>/download', print_job_views.download_print_job, name='download_print_job'),
    path('print-jobs/<uuid:job_id>/manifest', print_job_views.print_job_manifest, name='print_job_manifest'),
    path('print-jobs/<uuid:job_id>/cancel', print_job_views.cancel_print_job, name='cancel_print_job'),
    path('print-jobs/<uuid:job_id>/acknowledgements', print_job_views.acknowledge_print_job,
         name='acknowledge_print_job'),
    path('print-jobs/<uuid:job_id>/audit', print_job_views.print_job_audit, name='print_job_audit'),
    path('selection-matrix', selection_views.selection_matrix, name='selection_matrix'),
    path('selection-matrix/<uuid:enrollment_id>/problems/<str:problem_code>/submissions',
         selection_views.eligible_submission_revisions, name='eligible_submission_revisions'),
    path('selection-matrix/<uuid:enrollment_id>/problems/<str:problem_code>/selection',
         selection_views.save_submission_selection, name='save_submission_selection'),
    path('bundles', bundle_views.selection_bundles, name='selection_bundles'),
    path('bundles/<uuid:bundle_id>', bundle_views.selection_bundle_detail, name='selection_bundle_detail'),
    path('bundles/<uuid:bundle_id>/confirmation-challenge', candidate_review_views.confirmation_challenge,
         name='confirmation_challenge'),
    path('bundles/<uuid:bundle_id>/confirm', candidate_confirmation_views.confirm_bundle, name='confirm_bundle'),
    path('bundles/<uuid:bundle_id>/supersede', bundle_views.supersede_selection_bundle,
         name='supersede_selection_bundle'),
    path('assisted-confirmation-requests', assisted_views.create_assistance, name='create_assistance'),
    path('assisted-confirmation-requests/<uuid:request_id>/witness-ack', assisted_views.witness_ack,
         name='witness_ack'),
    path('assisted-confirmation-requests/<uuid:request_id>/confirmation-challenge', assisted_views.assisted_challenge,
         name='assisted_challenge'),
]
