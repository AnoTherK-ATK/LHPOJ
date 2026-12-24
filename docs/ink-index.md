# Tra cứu URL và template LHPOJ

Mốc **888759af** · [Kế hoạch chuyển đổi](ink-plan.md). Bảng trích tĩnh từ hai URLconf, giữ thứ tự và tên trùng. Cột dòng trỏ vào file gốc. `[<int:page>]` biểu thị hai khai báo của `paged_list_view`. Regex giữ nguyên đoạn `^` tại điểm ghép. Kiểm tra include ngoài, cờ sync, newsletter, impersonate, cấu hình local và flatpage qua middleware khi chạy Django.

## URL

| Khai báo | Mẫu | Tên | View hoặc include |
|---|---|---|---|
| [dmoj 104](../dmoj/urls.py#L104) | `/` | `home` | `blog.PostList.as_view(template_name='home.html', title=_('Home'))` |
| [dmoj 105](../dmoj/urls.py#L105) | `/500/` | `—` | `exception` |
| [dmoj 106](../dmoj/urls.py#L106) | `/admin/` | `—` | `admin.site.urls` |
| [dmoj 107](../dmoj/urls.py#L107) | `/i18n/` | `—` | `include('django.conf.urls.i18n')` |
| [dmoj 37](../dmoj/urls.py#L37) | `/accounts/activate/complete/` | `registration_activation_complete` | `TitledTemplateView.as_view(template_name='registration/activation_complete.html', title=_('Activation Successful!'))` |
| [dmoj 43](../dmoj/urls.py#L43) | `/accounts/activate/<str:activation_key>/` | `registration_activate` | `ActivationView` |
| [dmoj 44](../dmoj/urls.py#L44) | `/accounts/register/` | `registration_register` | `RegistrationView` |
| [dmoj 45](../dmoj/urls.py#L45) | `/accounts/register/complete/` | `registration_complete` | `TitledTemplateView.as_view(template_name=REGISTRATION_COMPLETE_TEMPLATE, title=_('Registration Completed'))` |
| [dmoj 49](../dmoj/urls.py#L49) | `/accounts/register/closed/` | `registration_disallowed` | `TitledTemplateView.as_view(template_name='registration/registration_closed.html', title=_('Registration Not Allowed'))` |
| [dmoj 53](../dmoj/urls.py#L53) | `/accounts/login/` | `auth_login` | `user.CustomLoginView` |
| [dmoj 54](../dmoj/urls.py#L54) | `/accounts/logout/` | `auth_logout` | `user.UserLogoutView` |
| [dmoj 55](../dmoj/urls.py#L55) | `/accounts/password/change/` | `password_change` | `user.CustomPasswordChangeView` |
| [dmoj 56](../dmoj/urls.py#L56) | `/accounts/password/change/done/` | `password_change_done` | `auth_views.PasswordChangeDoneView.as_view(template_name='registration/password_change_done.html', title=_('Password change successful'))` |
| [dmoj 60](../dmoj/urls.py#L60) | `/accounts/password/reset/` | `password_reset` | `user.CustomPasswordResetView` |
| [dmoj 61](../dmoj/urls.py#L61) | `/accounts/^password/reset/confirm/(?P<uidb64>[0-9A-Za-z]+)-(?P<token>.+)/$` | `password_reset_confirm` | `auth_views.PasswordResetConfirmView.as_view(template_name='registration/password_reset_confirm.html', title=_('Enter new password'))` |
| [dmoj 66](../dmoj/urls.py#L66) | `/accounts/password/reset/complete/` | `password_reset_complete` | `auth_views.PasswordResetCompleteView.as_view(template_name='registration/password_reset_complete.html', title=_('Password reset complete'))` |
| [dmoj 70](../dmoj/urls.py#L70) | `/accounts/password/reset/done/` | `password_reset_done` | `auth_views.PasswordResetDoneView.as_view(template_name='registration/password_reset_done.html', title=_('Password reset sent'))` |
| [dmoj 74](../dmoj/urls.py#L74) | `/accounts/social/error/` | `social_auth_error` | `register.social_auth_error` |
| [dmoj 76](../dmoj/urls.py#L76) | `/accounts/2fa/` | `login_2fa` | `two_factor.TwoFactorLoginView` |
| [dmoj 77](../dmoj/urls.py#L77) | `/accounts/2fa/enable/` | `enable_2fa` | `two_factor.TOTPEnableView` |
| [dmoj 78](../dmoj/urls.py#L78) | `/accounts/2fa/refresh/` | `refresh_2fa` | `two_factor.TOTPRefreshView` |
| [dmoj 79](../dmoj/urls.py#L79) | `/accounts/2fa/disable/` | `disable_2fa` | `two_factor.TOTPDisableView` |
| [dmoj 80](../dmoj/urls.py#L80) | `/accounts/2fa/webauthn/attest/` | `webauthn_attest` | `two_factor.WebAuthnAttestationView` |
| [dmoj 81](../dmoj/urls.py#L81) | `/accounts/2fa/webauthn/assert/` | `webauthn_assert` | `two_factor.WebAuthnAttestView` |
| [dmoj 82](../dmoj/urls.py#L82) | `/accounts/2fa/webauthn/delete/<int:pk>` | `webauthn_delete` | `two_factor.WebAuthnDeleteView` |
| [dmoj 83](../dmoj/urls.py#L83) | `/accounts/2fa/scratchcode/generate/` | `generate_scratch_codes` | `user.generate_scratch_codes` |
| [dmoj 85](../dmoj/urls.py#L85) | `/accounts/api/token/generate/` | `generate_api_token` | `user.generate_api_token` |
| [dmoj 86](../dmoj/urls.py#L86) | `/accounts/api/token/remove/` | `remove_api_token` | `user.remove_api_token` |
| [dmoj 109](../dmoj/urls.py#L109) | `/` | `—` | `include('social_django.urls')` |
| [urlshortener 6](../urlshortener/urls.py#L6) | `/shorteners/` | `urlshortener_list` | `views.URLShortenerListView` |
| [urlshortener 7](../urlshortener/urls.py#L7) | `/shorteners/create/` | `urlshortener_create` | `views.URLShortenerCreateView` |
| [urlshortener 8](../urlshortener/urls.py#L8) | `/shorteners/<str:short_code>/` | `urlshortener_detail` | `views.URLShortenerDetailView` |
| [urlshortener 9](../urlshortener/urls.py#L9) | `/shorteners/<str:short_code>/edit/` | `urlshortener_edit` | `views.URLShortenerEditView` |
| [urlshortener 10](../urlshortener/urls.py#L10) | `/shorteners/<str:short_code>/delete/` | `urlshortener_delete` | `views.URLShortenerDeleteView` |
| [dmoj 115](../dmoj/urls.py#L115) | `/problems/` | `problem_list` | `problem.ProblemList` |
| [dmoj 116](../dmoj/urls.py#L116) | `/problems/random/` | `problem_random` | `problem.RandomProblem` |
| [dmoj 117](../dmoj/urls.py#L117) | `/problems/create` | `problem_create` | `problem.ProblemCreate` |
| [dmoj 118](../dmoj/urls.py#L118) | `/problems/import-polygon` | `problem_import_polygon` | `problem.ProblemImportPolygon` |
| [dmoj 122](../dmoj/urls.py#L122) | `/problem/<str:problem>` | `problem_detail` | `problem.ProblemDetail` |
| [dmoj 123](../dmoj/urls.py#L123) | `/problem/<str:problem>/comments` | `problem_comments` | `problem.ProblemComments` |
| [dmoj 124](../dmoj/urls.py#L124) | `/problem/<str:problem>/edit` | `problem_edit` | `problem.ProblemEdit` |
| [dmoj 125](../dmoj/urls.py#L125) | `/problem/<str:problem>/edit-type-group` | `problem_edit_type_group` | `problem.ProblemEditTypeGroup` |
| [dmoj 126](../dmoj/urls.py#L126) | `/problem/<str:problem>/editorial` | `problem_editorial` | `problem.ProblemSolution` |
| [dmoj 127](../dmoj/urls.py#L127) | `/problem/<str:problem>/editorial/comments` | `problem_editorial_comments` | `problem.ProblemSolutionComments` |
| [dmoj 128](../dmoj/urls.py#L128) | `/problem/<str:problem>/raw` | `problem_raw` | `xframe_options_sameorigin(problem.ProblemRaw)` |
| [dmoj 129](../dmoj/urls.py#L129) | `/problem/<str:problem>/pdf` | `problem_pdf` | `problem.ProblemPdfView` |
| [dmoj 130](../dmoj/urls.py#L130) | `/problem/<str:problem>/pdf/<slug:language>` | `problem_pdf` | `problem.ProblemPdfView` |
| [dmoj 131](../dmoj/urls.py#L131) | `/problem/<str:problem>/clone` | `problem_clone` | `problem.ProblemClone` |
| [dmoj 132](../dmoj/urls.py#L132) | `/problem/<str:problem>/delete` | `problem_delete` | `problem.ProblemDelete` |
| [dmoj 133](../dmoj/urls.py#L133) | `/problem/<str:problem>/submit` | `problem_submit` | `problem.ProblemSubmit` |
| [dmoj 134](../dmoj/urls.py#L134) | `/problem/<str:problem>/resubmit/<int:submission>` | `problem_submit` | `problem.ProblemSubmit` |
| [dmoj 135](../dmoj/urls.py#L135) | `/problem/<str:problem>/update-polygon` | `problem_update_polygon` | `problem.ProblemUpdatePolygon` |
| [dmoj 137](../dmoj/urls.py#L137) | `/problem/<str:problem>/rank/[<int:page>]` | `ranked_submissions` | `ranked_submission.RankedSubmissions` |
| [dmoj 138](../dmoj/urls.py#L138) | `/problem/<str:problem>/submissions/[<int:page>]` | `chronological_submissions` | `submission.ProblemSubmissions` |
| [dmoj 139](../dmoj/urls.py#L139) | `/problem/<str:problem>/submissions/<str:user>/[<int:page>]` | `user_submissions` | `submission.UserProblemSubmissions` |
| [dmoj 141](../dmoj/urls.py#L141) | `/problem/<str:problem>/` | `—` | `lambda _, problem: HttpResponsePermanentRedirect(reverse('problem_detail', args=[problem]))` |
| [dmoj 143](../dmoj/urls.py#L143) | `/problem/<str:problem>/test_data` | `problem_data` | `ProblemDataView` |
| [dmoj 144](../dmoj/urls.py#L144) | `/problem/<str:problem>/test_data/init` | `problem_data_init` | `problem_init_view` |
| [dmoj 145](../dmoj/urls.py#L145) | `/problem/<str:problem>/test_data/diff` | `problem_submission_diff` | `ProblemSubmissionDiff` |
| [dmoj 146](../dmoj/urls.py#L146) | `/problem/<str:problem>/data/<path:path>` | `problem_data_file` | `problem_data_file` |
| [dmoj 148](../dmoj/urls.py#L148) | `/problem/<str:problem>/download/package` | `problem_download_full_package` | `problem_download.DownloadProblemFullPackage` |
| [dmoj 151](../dmoj/urls.py#L151) | `/problem/<str:problem>/tickets/` | `problem_ticket_list` | `ticket.ProblemTicketListView` |
| [dmoj 152](../dmoj/urls.py#L152) | `/problem/<str:problem>/tickets/new` | `new_problem_ticket` | `ticket.NewProblemTicketView` |
| [dmoj 155](../dmoj/urls.py#L155) | `/problem/<str:problem>/manage/submission` | `problem_manage_submissions` | `problem_manage.ManageProblemSubmissionView` |
| [dmoj 156](../dmoj/urls.py#L156) | `/problem/<str:problem>/manage/submission/rejudge` | `problem_submissions_rejudge` | `problem_manage.RejudgeSubmissionsView` |
| [dmoj 157](../dmoj/urls.py#L157) | `/problem/<str:problem>/manage/submission/rejudge/preview` | `problem_submissions_rejudge_preview` | `problem_manage.PreviewRejudgeSubmissionsView` |
| [dmoj 159](../dmoj/urls.py#L159) | `/problem/<str:problem>/manage/submission/rejudge/success/<slug:task_id>` | `problem_submissions_rejudge_success` | `problem_manage.rejudge_success` |
| [dmoj 161](../dmoj/urls.py#L161) | `/problem/<str:problem>/manage/submission/rescore/all` | `problem_submissions_rescore_all` | `problem_manage.RescoreAllSubmissionsView` |
| [dmoj 163](../dmoj/urls.py#L163) | `/problem/<str:problem>/manage/submission/rescore/success/<slug:task_id>` | `problem_submissions_rescore_success` | `problem_manage.rescore_success` |
| [dmoj 169](../dmoj/urls.py#L169) | `/tags/` | `tagproblem_list` | `tag.TagProblemList` |
| [dmoj 170](../dmoj/urls.py#L170) | `/tags/create` | `tagproblem_create` | `tag.TagProblemCreate` |
| [dmoj 171](../dmoj/urls.py#L171) | `/tags/random/` | `tagproblem_random` | `tag.TagRandomProblem` |
| [dmoj 172](../dmoj/urls.py#L172) | `/tags/find` | `tagproblem_find` | `tag.TagFindProblem` |
| [dmoj 176](../dmoj/urls.py#L176) | `/tag/<str:tagproblem>` | `tagproblem_detail` | `tag.TagProblemDetail` |
| [dmoj 177](../dmoj/urls.py#L177) | `/tag/<str:tagproblem>/comments` | `tagproblem_comments` | `tag.TagProblemComments` |
| [dmoj 178](../dmoj/urls.py#L178) | `/tag/<str:tagproblem>/assign` | `tagproblem_assign` | `tag.TagProblemAssign` |
| [dmoj 179](../dmoj/urls.py#L179) | `/tag/<str:tagproblem>/` | `—` | `lambda _, tagproblem: HttpResponsePermanentRedirect(reverse('tagproblem_detail', args=[tagproblem]))` |
| [dmoj 182](../dmoj/urls.py#L182) | `/submissions/[<int:page>]` | `all_submissions` | `submission.AllSubmissions` |
| [dmoj 183](../dmoj/urls.py#L183) | `/submissions/diff` | `diff_submissions` | `submission.SubmissionSourceDiff` |
| [dmoj 184](../dmoj/urls.py#L184) | `/submissions/user/<str:user>/[<int:page>]` | `all_user_submissions` | `submission.AllUserSubmissions` |
| [dmoj 186](../dmoj/urls.py#L186) | `/src/<int:submission>` | `submission_source` | `submission.SubmissionSource` |
| [dmoj 187](../dmoj/urls.py#L187) | `/src/<int:submission>/raw` | `submission_source_raw` | `submission.SubmissionSourceRaw` |
| [dmoj 188](../dmoj/urls.py#L188) | `/src/<int:submission>/download` | `submission_source_download` | `submission.SubmissionSourceDownload` |
| [dmoj 192](../dmoj/urls.py#L192) | `/submission/<int:submission>` | `submission_status` | `submission.SubmissionStatus` |
| [dmoj 193](../dmoj/urls.py#L193) | `/submission/<int:submission>/abort` | `submission_abort` | `submission.abort_submission` |
| [dmoj 197](../dmoj/urls.py#L197) | `/users/` | `user_list` | `user.users` |
| [dmoj 198](../dmoj/urls.py#L198) | `/users/<int:page>` | `—` | `lambda request, page: HttpResponsePermanentRedirect('%s?page=%s' % (reverse('user_list'), page))` |
| [dmoj 200](../dmoj/urls.py#L200) | `/users/find` | `user_ranking_redirect` | `user.user_ranking_redirect` |
| [dmoj 203](../dmoj/urls.py#L203) | `/user` | `user_page` | `user.UserAboutPage` |
| [dmoj 204](../dmoj/urls.py#L204) | `/edit/profile/` | `user_edit_profile` | `user.edit_profile` |
| [dmoj 205](../dmoj/urls.py#L205) | `/set-theme/` | `set_theme` | `user.set_theme` |
| [dmoj 206](../dmoj/urls.py#L206) | `/data/prepare/` | `user_prepare_data` | `user.UserPrepareData` |
| [dmoj 207](../dmoj/urls.py#L207) | `/data/download/` | `user_download_data` | `user.UserDownloadData` |
| [dmoj 209](../dmoj/urls.py#L209) | `/user/<str:user>` | `user_page` | `user.UserAboutPage` |
| [dmoj 210](../dmoj/urls.py#L210) | `/user/<str:user>/ban` | `user_ban` | `user.UserBan` |
| [dmoj 211](../dmoj/urls.py#L211) | `/user/<str:user>/unban` | `user_unban` | `user.UserUnban` |
| [dmoj 212](../dmoj/urls.py#L212) | `/user/<str:user>/blog/[<int:page>]` | `user_blog` | `user.UserBlogPage` |
| [dmoj 213](../dmoj/urls.py#L213) | `/user/<str:user>/comment/[<int:page>]` | `user_comment` | `user.UserCommentPage` |
| [dmoj 215](../dmoj/urls.py#L215) | `/user/<str:user>/solved/` | `user_problems` | `user.UserProblemsPage` |
| [dmoj 216](../dmoj/urls.py#L216) | `/user/<str:user>/solved/ajax` | `user_pp_ajax` | `user.UserPerformancePointsAjax` |
| [dmoj 218](../dmoj/urls.py#L218) | `/user/<str:user>/submissions/[<int:page>]` | `all_user_submissions_old` | `submission.AllUserSubmissions` |
| [dmoj 219](../dmoj/urls.py#L219) | `/user/<str:user>/submissions/` | `—` | `lambda _, user: HttpResponsePermanentRedirect(reverse('all_user_submissions', args=[user]))` |
| [dmoj 222](../dmoj/urls.py#L222) | `/user/<str:user>/` | `—` | `lambda _, user: HttpResponsePermanentRedirect(reverse('user_page', args=[user]))` |
| [dmoj 225](../dmoj/urls.py#L225) | `/comments/upvote` | `comment_upvote` | `comment.upvote_comment` |
| [dmoj 226](../dmoj/urls.py#L226) | `/comments/downvote` | `comment_downvote` | `comment.downvote_comment` |
| [dmoj 227](../dmoj/urls.py#L227) | `/comments/hide` | `comment_hide` | `comment.comment_hide` |
| [dmoj 229](../dmoj/urls.py#L229) | `/comments/<int:id>/edit` | `comment_edit` | `comment.CommentEdit` |
| [dmoj 230](../dmoj/urls.py#L230) | `/comments/<int:id>/history/ajax` | `comment_revision_ajax` | `comment.CommentRevisionAjax` |
| [dmoj 231](../dmoj/urls.py#L231) | `/comments/<int:id>/edit/ajax` | `comment_edit_ajax` | `comment.CommentEditAjax` |
| [dmoj 232](../dmoj/urls.py#L232) | `/comments/<int:id>/votes/ajax` | `comment_votes_ajax` | `comment.CommentVotesAjax` |
| [dmoj 233](../dmoj/urls.py#L233) | `/comments/<int:id>/render` | `comment_content` | `comment.CommentContent` |
| [dmoj 236](../dmoj/urls.py#L236) | `/contests/[<int:page>]` | `contest_list` | `contests.ContestList` |
| [dmoj 237](../dmoj/urls.py#L237) | `/contests.ics` | `contest_ical` | `contests.ContestICal` |
| [dmoj 238](../dmoj/urls.py#L238) | `/contests/<int:year>/<int:month>/` | `contest_calendar` | `contests.ContestCalendar` |
| [dmoj 239](../dmoj/urls.py#L239) | `/contests/new` | `contest_new` | `contests.CreateContest` |
| [dmoj 241](../dmoj/urls.py#L241) | `/^contests/tag/(?P<name>[a-z-]+)` | `contest_tag` | `contests.ContestTagDetail` |
| [dmoj 242](../dmoj/urls.py#L242) | `/^contests/tag/(?P<name>[a-z-]+)/ajax` | `contest_tag_ajax` | `contests.ContestTagDetailAjax` |
| [dmoj 246](../dmoj/urls.py#L246) | `/contest/<str:contest>` | `contest_view` | `contests.ContestDetail` |
| [dmoj 247](../dmoj/urls.py#L247) | `/contest/<str:contest>/comments` | `contest_comments` | `contests.ContestComments` |
| [dmoj 248](../dmoj/urls.py#L248) | `/contest/<str:contest>/all` | `contest_all_problems` | `contests.ContestAllProblems` |
| [dmoj 249](../dmoj/urls.py#L249) | `/contest/<str:contest>/edit` | `contest_edit` | `contests.EditContest` |
| [dmoj 250](../dmoj/urls.py#L250) | `/contest/<str:contest>/moss` | `contest_moss` | `contests.ContestMossView` |
| [dmoj 251](../dmoj/urls.py#L251) | `/contest/<str:contest>/moss/delete` | `contest_moss_delete` | `contests.ContestMossDelete` |
| [dmoj 252](../dmoj/urls.py#L252) | `/contest/<str:contest>/announce` | `contest_announce` | `contests.ContestAnnounce` |
| [dmoj 253](../dmoj/urls.py#L253) | `/contest/<str:contest>/clone` | `contest_clone` | `contests.ContestClone` |
| [dmoj 254](../dmoj/urls.py#L254) | `/contest/<str:contest>/ranking/` | `contest_ranking` | `contests.ContestRanking` |
| [dmoj 255](../dmoj/urls.py#L255) | `/contest/<str:contest>/replay/<int:version>/` | `contest_replay_data` | `contests.ContestReplayData` |
| [dmoj 256](../dmoj/urls.py#L256) | `/contest/<str:contest>/public_ranking/` | `contest_public_ranking` | `contests.ContestPublicRanking` |
| [dmoj 257](../dmoj/urls.py#L257) | `/contest/<str:contest>/official_ranking/` | `contest_official_ranking` | `contests.ContestOfficialRanking` |
| [dmoj 258](../dmoj/urls.py#L258) | `/contest/<str:contest>/register` | `contest_register` | `contests.ContestRegister` |
| [dmoj 259](../dmoj/urls.py#L259) | `/contest/<str:contest>/join` | `contest_join` | `contests.ContestJoin` |
| [dmoj 260](../dmoj/urls.py#L260) | `/contest/<str:contest>/leave` | `contest_leave` | `contests.ContestLeave` |
| [dmoj 261](../dmoj/urls.py#L261) | `/contest/<str:contest>/stats` | `contest_stats` | `contests.ContestStats` |
| [dmoj 262](../dmoj/urls.py#L262) | `/contest/<str:contest>/data/prepare/` | `contest_prepare_data` | `contests.ContestPrepareData` |
| [dmoj 263](../dmoj/urls.py#L263) | `/contest/<str:contest>/data/download/` | `contest_download_data` | `contests.ContestDownloadData` |
| [dmoj 264](../dmoj/urls.py#L264) | `/contest/<str:contest>/make_problems_public` | `contest_problems_make_public` | `contests.ContestProblemMakePublic` |
| [dmoj 267](../dmoj/urls.py#L267) | `/contest/<str:contest>/rank/<str:problem>/[<int:page>]` | `contest_ranked_submissions` | `ranked_submission.ContestRankedSubmission` |
| [dmoj 270](../dmoj/urls.py#L270) | `/contest/<str:contest>/submissions/[<int:page>]` | `contest_all_submissions` | `submission.AllContestSubmissions` |
| [dmoj 272](../dmoj/urls.py#L272) | `/contest/<str:contest>/submissions/<str:user>/[<int:page>]` | `contest_all_user_submissions` | `submission.UserAllContestSubmissions` |
| [dmoj 274](../dmoj/urls.py#L274) | `/contest/<str:contest>/submissions/<str:user>/<str:problem>/[<int:page>]` | `contest_user_submissions` | `submission.UserContestSubmissions` |
| [dmoj 277](../dmoj/urls.py#L277) | `/contest/<str:contest>/participation/disqualify` | `contest_participation_disqualify` | `contests.ContestParticipationDisqualify` |
| [dmoj 280](../dmoj/urls.py#L280) | `/contest/<str:contest>/` | `—` | `lambda _, contest: HttpResponsePermanentRedirect(reverse('contest_view', args=[contest]))` |
| [dmoj 284](../dmoj/urls.py#L284) | `/contributors/` | `contributors_list` | `user.ContribList` |
| [dmoj 285](../dmoj/urls.py#L285) | `/contributors/<int:page>` | `—` | `lambda request, page: HttpResponsePermanentRedirect('%s?page=%s' % (reverse('contributors_list'), page))` |
| [dmoj 287](../dmoj/urls.py#L287) | `/contributors/find` | `user_contributor_redirect` | `user.user_contributor_redirect` |
| [dmoj 290](../dmoj/urls.py#L290) | `/organizations/` | `organization_list` | `organization.OrganizationList` |
| [dmoj 291](../dmoj/urls.py#L291) | `/organizations/create` | `organization_create` | `organization.CreateOrganization` |
| [dmoj 292](../dmoj/urls.py#L292) | `/organization/<int:pk>-<path:suffix>` | `—` | `lambda _, pk, suffix: HttpResponsePermanentRedirect('/organization/%s' % suffix)` |
| [dmoj 295](../dmoj/urls.py#L295) | `/organization/<slug:slug>` | `organization_home` | `organization.OrganizationHome` |
| [dmoj 296](../dmoj/urls.py#L296) | `/organization/<slug:slug>/<int:page>` | `organization_home` | `organization.OrganizationHome` |
| [dmoj 298](../dmoj/urls.py#L298) | `/organization/<slug:slug>/users/` | `organization_users` | `organization.OrganizationUsers` |
| [dmoj 299](../dmoj/urls.py#L299) | `/organization/<slug:slug>/users/find` | `org_user_ranking_redirect` | `organization.org_user_ranking_redirect` |
| [dmoj 301](../dmoj/urls.py#L301) | `/organization/<slug:slug>/join` | `join_organization` | `organization.JoinOrganization` |
| [dmoj 302](../dmoj/urls.py#L302) | `/organization/<slug:slug>/leave` | `leave_organization` | `organization.LeaveOrganization` |
| [dmoj 303](../dmoj/urls.py#L303) | `/organization/<slug:slug>/edit` | `edit_organization` | `organization.EditOrganization` |
| [dmoj 304](../dmoj/urls.py#L304) | `/organization/<slug:slug>/quota/add` | `organization_quota_add` | `organization.OrganizationQuotaAdd` |
| [dmoj 305](../dmoj/urls.py#L305) | `/organization/<slug:slug>/quota/<int:quota_id>/delete` | `organization_quota_delete` | `organization.OrganizationQuotaDelete` |
| [dmoj 307](../dmoj/urls.py#L307) | `/organization/<slug:slug>/kick` | `organization_user_kick` | `organization.KickUserWidgetView` |
| [dmoj 308](../dmoj/urls.py#L308) | `/organization/<slug:slug>/usage` | `organization_monthly_usage` | `organization.OrganizationStorageDashboard` |
| [dmoj 309](../dmoj/urls.py#L309) | `/organization/<slug:slug>/problems/` | `problem_list_organization` | `organization.ProblemListOrganization` |
| [dmoj 310](../dmoj/urls.py#L310) | `/organization/<slug:slug>/problems/bulk-delete` | `organization_problems_bulk_delete` | `organization.BulkDeleteOrganizationProblems` |
| [dmoj 312](../dmoj/urls.py#L312) | `/organization/<slug:slug>/contests/` | `contest_list_organization` | `organization.ContestListOrganization` |
| [dmoj 313](../dmoj/urls.py#L313) | `/organization/<slug:slug>/submissions/[<int:page>]` | `submission_list_organization` | `organization.SubmissionListOrganization` |
| [dmoj 315](../dmoj/urls.py#L315) | `/organization/<slug:slug>/problem-create` | `problem_create_organization` | `organization.ProblemCreateOrganization` |
| [dmoj 316](../dmoj/urls.py#L316) | `/organization/<slug:slug>/contest-create` | `contest_create_organization` | `organization.ContestCreateOrganization` |
| [dmoj 318](../dmoj/urls.py#L318) | `/organization/<slug:slug>/request` | `request_organization` | `organization.RequestJoinOrganization` |
| [dmoj 319](../dmoj/urls.py#L319) | `/organization/<slug:slug>/request/<int:rpk>` | `request_organization_detail` | `organization.OrganizationRequestDetail` |
| [dmoj 322](../dmoj/urls.py#L322) | `/organization/<slug:slug>/requests/pending` | `organization_requests_pending` | `organization.OrganizationRequestView` |
| [dmoj 323](../dmoj/urls.py#L323) | `/organization/<slug:slug>/requests/log` | `organization_requests_log` | `organization.OrganizationRequestLog` |
| [dmoj 324](../dmoj/urls.py#L324) | `/organization/<slug:slug>/requests/approved` | `organization_requests_approved` | `organization.OrganizationRequestLog.as_view(states=('A',), tab='approved')` |
| [dmoj 326](../dmoj/urls.py#L326) | `/organization/<slug:slug>/requests/rejected` | `organization_requests_rejected` | `organization.OrganizationRequestLog.as_view(states=('R',), tab='rejected')` |
| [dmoj 331](../dmoj/urls.py#L331) | `/organization/<slug:slug>/post/new` | `blog_post_create_organization` | `organization.BlogPostCreateOrganization` |
| [dmoj 334](../dmoj/urls.py#L334) | `/organization/<slug:slug>/` | `—` | `lambda _, slug: HttpResponsePermanentRedirect(reverse('organization_home', args=[slug]))` |
| [dmoj 337](../dmoj/urls.py#L337) | `/runtimes/` | `runtime_list` | `language.LanguageList` |
| [dmoj 338](../dmoj/urls.py#L338) | `/runtimes/matrix/` | `version_matrix` | `status.version_matrix` |
| [dmoj 339](../dmoj/urls.py#L339) | `/status/` | `status_all` | `status.status_all` |
| [dmoj 340](../dmoj/urls.py#L340) | `/status/oj/` | `status_oj` | `status.status_oj` |
| [dmoj 342](../dmoj/urls.py#L342) | `/blogs/[<int:page>]` | `blog_modern_list` | `blog.ModernBlogList` |
| [dmoj 343](../dmoj/urls.py#L343) | `/posts/[<int:page>]` | `blog_post_list` | `blog.PostList` |
| [dmoj 344](../dmoj/urls.py#L344) | `/posts/new` | `blog_post_new` | `blog.BlogPostCreate` |
| [dmoj 345](../dmoj/urls.py#L345) | `/posts/upvote` | `blog_upvote` | `blog.upvote_blog` |
| [dmoj 346](../dmoj/urls.py#L346) | `/posts/downvote` | `blog_downvote` | `blog.downvote_blog` |
| [dmoj 348](../dmoj/urls.py#L348) | `/post/<int:id>-<slug:slug>` | `blog_post` | `blog.PostView` |
| [dmoj 349](../dmoj/urls.py#L349) | `/post/<int:id>-<slug:slug>/modern` | `blog_post_modern` | `blog.PostModernView` |
| [dmoj 350](../dmoj/urls.py#L350) | `/post/<int:id>-<slug:slug>/comments` | `blog_post_comments` | `blog.PostComments` |
| [dmoj 351](../dmoj/urls.py#L351) | `/post/<int:id>-<slug:slug>/edit` | `blog_post_edit` | `blog.BlogPostEdit` |
| [dmoj 352](../dmoj/urls.py#L352) | `/post/<int:id>-<slug:slug>/delete` | `blog_post_delete` | `blog.BlogPostDelete` |
| [dmoj 353](../dmoj/urls.py#L353) | `/post/<int:id>-<slug:slug>/` | `—` | `lambda _, id, slug: HttpResponsePermanentRedirect(reverse('blog_post', args=[id, slug]))` |
| [dmoj 356](../dmoj/urls.py#L356) | `/license/<str:key>` | `license` | `license.LicenseDetail` |
| [dmoj 358](../dmoj/urls.py#L358) | `/mailgun/mail_activate/` | `mailgun_activate` | `mailgun.MailgunActivationView` |
| [dmoj 361](../dmoj/urls.py#L361) | `/widgets/rejudge` | `submission_rejudge` | `widgets.rejudge_submission` |
| [dmoj 362](../dmoj/urls.py#L362) | `/widgets/single_submission` | `submission_single_query` | `submission.single_submission` |
| [dmoj 363](../dmoj/urls.py#L363) | `/widgets/submission_testcases` | `submission_testcases_query` | `submission.SubmissionTestCaseQuery` |
| [dmoj 364](../dmoj/urls.py#L364) | `/widgets/status-table` | `status_table` | `status.status_table` |
| [dmoj 366](../dmoj/urls.py#L366) | `/widgets/template` | `language_template_ajax` | `problem.LanguageTemplateAjax` |
| [dmoj 369](../dmoj/urls.py#L369) | `/widgets/select2/user_search` | `user_search_select2_ajax` | `UserSearchSelect2View` |
| [dmoj 370](../dmoj/urls.py#L370) | `/widgets/select2/org_users/<slug:slug>` | `org_user_search_select2_ajax` | `OrganizationUserSearchSelect2View` |
| [dmoj 372](../dmoj/urls.py#L372) | `/widgets/select2/ticket_user` | `ticket_user_select2_ajax` | `TicketUserSelect2View` |
| [dmoj 373](../dmoj/urls.py#L373) | `/widgets/select2/ticket_assignee` | `ticket_assignee_select2_ajax` | `AssigneeSelect2View` |
| [dmoj 377](../dmoj/urls.py#L377) | `/widgets/preview/default` | `default_preview` | `preview.DefaultMarkdownPreviewView` |
| [dmoj 378](../dmoj/urls.py#L378) | `/widgets/preview/problem` | `problem_preview` | `preview.ProblemMarkdownPreviewView` |
| [dmoj 379](../dmoj/urls.py#L379) | `/widgets/preview/blog` | `blog_preview` | `preview.BlogMarkdownPreviewView` |
| [dmoj 380](../dmoj/urls.py#L380) | `/widgets/preview/contest` | `contest_preview` | `preview.ContestMarkdownPreviewView` |
| [dmoj 381](../dmoj/urls.py#L381) | `/widgets/preview/comment` | `comment_preview` | `preview.CommentMarkdownPreviewView` |
| [dmoj 382](../dmoj/urls.py#L382) | `/widgets/preview/flatpage` | `flatpage_preview` | `preview.FlatPageMarkdownPreviewView` |
| [dmoj 383](../dmoj/urls.py#L383) | `/widgets/preview/profile` | `profile_preview` | `preview.ProfileMarkdownPreviewView` |
| [dmoj 384](../dmoj/urls.py#L384) | `/widgets/preview/organization` | `organization_preview` | `preview.OrganizationMarkdownPreviewView` |
| [dmoj 385](../dmoj/urls.py#L385) | `/widgets/preview/solution` | `solution_preview` | `preview.SolutionMarkdownPreviewView` |
| [dmoj 386](../dmoj/urls.py#L386) | `/widgets/preview/license` | `license_preview` | `preview.LicenseMarkdownPreviewView` |
| [dmoj 387](../dmoj/urls.py#L387) | `/widgets/preview/ticket` | `ticket_preview` | `preview.TicketMarkdownPreviewView` |
| [dmoj 391](../dmoj/urls.py#L391) | `/widgets/martor/upload-image` | `martor_image_uploader` | `martor_image_uploader` |
| [dmoj 392](../dmoj/urls.py#L392) | `/widgets/martor/search-user` | `martor_search_user` | `markdown_search_user` |
| [dmoj 397](../dmoj/urls.py#L397) | `/feed/problems/rss/` | `problem_rss` | `ProblemFeed()` |
| [dmoj 398](../dmoj/urls.py#L398) | `/feed/problems/atom/` | `problem_atom` | `AtomProblemFeed()` |
| [dmoj 399](../dmoj/urls.py#L399) | `/feed/comment/rss/` | `comment_rss` | `CommentFeed()` |
| [dmoj 400](../dmoj/urls.py#L400) | `/feed/comment/atom/` | `comment_atom` | `AtomCommentFeed()` |
| [dmoj 401](../dmoj/urls.py#L401) | `/feed/blog/rss/` | `blog_rss` | `BlogFeed()` |
| [dmoj 402](../dmoj/urls.py#L402) | `/feed/blog/atom/` | `blog_atom` | `AtomBlogFeed()` |
| [dmoj 405](../dmoj/urls.py#L405) | `/stats/data/all/` | `stats_data_all` | `stats.all_data` |
| [dmoj 408](../dmoj/urls.py#L408) | `/tickets/` | `ticket_list` | `ticket.TicketList` |
| [dmoj 409](../dmoj/urls.py#L409) | `/tickets/ajax` | `ticket_ajax` | `ticket.TicketListDataAjax` |
| [dmoj 410](../dmoj/urls.py#L410) | `/tickets/new` | `new_issue_ticket` | `ticket.NewIssueTicketView` |
| [dmoj 414](../dmoj/urls.py#L414) | `/notifications/` | `notification_list` | `notification.NotificationList` |
| [dmoj 415](../dmoj/urls.py#L415) | `/notifications/ajax` | `notification_ajax` | `notification.NotificationAjax` |
| [dmoj 416](../dmoj/urls.py#L416) | `/notifications/mark_read` | `notification_mark_read` | `notification.NotificationMarkRead` |
| [dmoj 420](../dmoj/urls.py#L420) | `/ticket/<int:pk>` | `ticket` | `ticket.TicketView` |
| [dmoj 421](../dmoj/urls.py#L421) | `/ticket/<int:pk>/ajax` | `ticket_message_ajax` | `ticket.TicketMessageDataAjax` |
| [dmoj 422](../dmoj/urls.py#L422) | `/ticket/<int:pk>/open` | `ticket_open` | `ticket.TicketStatusChangeView.as_view(open=True)` |
| [dmoj 423](../dmoj/urls.py#L423) | `/ticket/<int:pk>/close` | `ticket_close` | `ticket.TicketStatusChangeView.as_view(open=False)` |
| [dmoj 424](../dmoj/urls.py#L424) | `/ticket/<int:pk>/good` | `ticket_good` | `ticket.TicketStatusChangeView.as_view(contributive=True)` |
| [dmoj 425](../dmoj/urls.py#L425) | `/ticket/<int:pk>/norm` | `ticket_norm` | `ticket.TicketStatusChangeView.as_view(contributive=False)` |
| [dmoj 426](../dmoj/urls.py#L426) | `/ticket/<int:pk>/notes` | `ticket_notes` | `ticket.TicketNotesEditView` |
| [dmoj 429](../dmoj/urls.py#L429) | `/sitemap.xml` | `—` | `sitemap` |
| [dmoj 432](../dmoj/urls.py#L432) | `/judge-select2/profile/` | `profile_select2` | `UserSelect2View` |
| [dmoj 433](../dmoj/urls.py#L433) | `/judge-select2/organization_profile/<int:pk>/` | `organization_profile_select2` | `OrganizationUserSelect2View` |
| [dmoj 435](../dmoj/urls.py#L435) | `/judge-select2/organization/` | `organization_select2` | `OrganizationSelect2View` |
| [dmoj 436](../dmoj/urls.py#L436) | `/judge-select2/problem/` | `problem_select2` | `ProblemSelect2View` |
| [dmoj 437](../dmoj/urls.py#L437) | `/judge-select2/problem/public/` | `public_problem_select2` | `PublicProblemSelect2View` |
| [dmoj 438](../dmoj/urls.py#L438) | `/judge-select2/problem/org/<int:org_pk>/` | `org_problem_select2` | `OrganizationProblemSelect2View` |
| [dmoj 439](../dmoj/urls.py#L439) | `/judge-select2/contest/` | `contest_select2` | `ContestSelect2View` |
| [dmoj 440](../dmoj/urls.py#L440) | `/judge-select2/comment/` | `comment_select2` | `CommentSelect2View` |
| [dmoj 441](../dmoj/urls.py#L441) | `/judge-select2/tag/` | `tag_select2` | `TagSelect2View` |
| [dmoj 442](../dmoj/urls.py#L442) | `/judge-select2/taggroup/` | `taggroup_select2` | `TagGroupSelect2View` |
| [dmoj 446](../dmoj/urls.py#L446) | `/tasks/status/<slug:task_id>` | `task_status` | `tasks.task_status` |
| [dmoj 447](../dmoj/urls.py#L447) | `/tasks/ajax_status` | `task_status_ajax` | `tasks.task_status_ajax` |
| [dmoj 448](../dmoj/urls.py#L448) | `/tasks/success` | `—` | `tasks.demo_success` |
| [dmoj 449](../dmoj/urls.py#L449) | `/tasks/failure` | `—` | `tasks.demo_failure` |
| [dmoj 450](../dmoj/urls.py#L450) | `/tasks/progress` | `—` | `tasks.demo_progress` |
| [dmoj 453](../dmoj/urls.py#L453) | `/magazine/` | `magazine` | `MagazinePage` |
| [dmoj 455](../dmoj/urls.py#L455) | `/misc_config/` | `misc_config` | `MiscConfigEdit` |
| [dmoj 464](../dmoj/urls.py#L464) | `/newsletter/` | `—` | `include('newsletter.urls')` |
| [dmoj 466](../dmoj/urls.py#L466) | `/impersonate/` | `—` | `include('impersonate.urls')` |
| [dmoj 471](../dmoj/urls.py#L471) | `/api/v2/sync/contest/<str:contest_code>` | `api_contest_sync_detail` | `api.api_v2.APIContestSyncDetail` |
| [dmoj 476](../dmoj/urls.py#L476) | `/api/v2/sync/contest/<str:contest_code>/problems` | `api_contest_sync_problems` | `api.api_v2.APIContestSyncProblems` |
| [dmoj 481](../dmoj/urls.py#L481) | `/api/v2/sync/contest/<str:contest_code>/participants` | `api_contest_sync_participants` | `api.api_v2.APIContestSyncParticipants` |
| [dmoj 486](../dmoj/urls.py#L486) | `/api/v2/sync/contest/<str:contest_code>/submissions` | `api_contest_sync_submissions` | `api.api_v2.APIContestSyncSubmissions` |

## Phụ thuộc trực tiếp của template

Đường dẫn tính từ `templates/`. Xem tiếp dòng của template cha để tìm phụ thuộc kế thừa. Bảng ghi tham chiếu tĩnh và dấu hiệu trực tiếp trong file. Cần kiểm tra thêm widget, context, script ngoài và nhánh quyền trước khi gỡ thư viện.

| Template | Kế thừa, include, import | Dấu hiệu cần kiểm tra |
|---|---|---|
| [admin/auth/user/change_form.html](../templates/admin/auth/user/change_form.html) | admin/change_form.html | JS, jQuery |
| [admin/base_site.html](../templates/admin/base_site.html) | admin/base_site.html | JS, jQuery, POST, CSRF |
| [admin/judge/app_index.html](../templates/admin/judge/app_index.html) | admin/app_index.html | — |
| [admin/judge/contest/change_form.html](../templates/admin/judge/contest/change_form.html) | admin/change_form.html | JS, jQuery |
| [admin/judge/contest/change_list.html](../templates/admin/judge/contest/change_list.html) | reversion/change_list.html | — |
| [admin/judge/judge/change_form.html](../templates/admin/judge/judge/change_form.html) | admin/change_form.html | JS, jQuery |
| [admin/judge/problem/change_form.html](../templates/admin/judge/problem/change_form.html) | admin/change_form.html | JS, jQuery |
| [admin/judge/profile/change_form.html](../templates/admin/judge/profile/change_form.html) | admin/change_form.html | JS, jQuery |
| [admin/judge/submission/change_form.html](../templates/admin/judge/submission/change_form.html) | admin/change_form.html | JS, jQuery |
| [base.html](../templates/base.html) | extra_js.html, site-logo-fragment.html | JS, jQuery, POST, CSRF, toán, Select2, sự kiện, storage, avatar, compress |
| [blog/blog-list-tabs.html](../templates/blog/blog-list-tabs.html) | tabs-base.html | — |
| [blog/blog-post.html](../templates/blog/blog-post.html) | — | cache, Markdown |
| [blog/comments-tab.html](../templates/blog/comments-tab.html) | comments/media-js.html, comments/list.html | — |
| [blog/content.html](../templates/blog/content.html) | base.html, blog/media-js.html, comments/media-js.html, comments/lazy-load-js.html, comments/media-css.html, comments/list.html, mathjax-load.html | Martor, toán, cache, Markdown |
| [blog/edit.html](../templates/blog/edit.html) | base.html, leave-warning.html | JS, jQuery, POST, CSRF, Markdown |
| [blog/list.html](../templates/blog/list.html) | base.html, blog/media-js.html, blog/blog-list-tabs.html, blog/blog-post.html, list-pages.html, blog/top-rating.html, blog/top-contrib.html, mathjax-load.html | JS, jQuery, toán |
| [blog/media-js.html](../templates/blog/media-js.html) | — | JS, jQuery, Ajax, compress |
| [blog/modern-content.html](../templates/blog/modern-content.html) | base.html, blog/media-js.html, comments/media-js.html, comments/lazy-load-js.html, comments/media-css.html, comments/list.html, mathjax-load.html | JS, Martor, toán, compress, cache, Markdown |
| [blog/modern-list.html](../templates/blog/modern-list.html) | base.html, blog/media-js.html, list-pages.html, mathjax-load.html | toán, avatar, compress, cache, Markdown |
| [blog/preview.html](../templates/blog/preview.html) | — | toán, Markdown |
| [blog/top-contrib.html](../templates/blog/top-contrib.html) | — | — |
| [blog/top-rating.html](../templates/blog/top-rating.html) | — | — |
| [comments/base-media-js.html](../templates/comments/base-media-js.html) | — | JS, jQuery, Ajax, Ace, Martor, toán |
| [comments/content.html](../templates/comments/content.html) | — | Markdown |
| [comments/edit-ajax.html](../templates/comments/edit-ajax.html) | — | POST, CSRF |
| [comments/edit.html](../templates/comments/edit.html) | base.html, comments/edit-ajax.html | compress |
| [comments/lazy-load-js.html](../templates/comments/lazy-load-js.html) | — | JS, jQuery, toán |
| [comments/list.html](../templates/comments/list.html) | list-pages.html | POST, CSRF, avatar, Markdown |
| [comments/media-css.html](../templates/comments/media-css.html) | — | compress |
| [comments/media-js.html](../templates/comments/media-js.html) | comments/base-media-js.html | compress |
| [comments/preview.html](../templates/comments/preview.html) | — | toán, Markdown |
| [comments/revision-ajax.html](../templates/comments/revision-ajax.html) | — | Markdown |
| [comments/votes.html](../templates/comments/votes.html) | — | — |
| [common-content.html](../templates/common-content.html) | base.html, mathjax-load.html | JS, jQuery, toán, compress |
| [contest/access_code.html](../templates/contest/access_code.html) | base.html | POST, CSRF, Markdown |
| [contest/calendar.html](../templates/contest/calendar.html) | base.html, contest/contest-list-tabs.html | — |
| [contest/clone.html](../templates/contest/clone.html) | base.html | POST, CSRF |
| [contest/comments-tab.html](../templates/contest/comments-tab.html) | comments/media-js.html, comments/list.html | — |
| [contest/contest-all-problems.html](../templates/contest/contest-all-problems.html) | common-content.html, contest/contest-tabs.html, problem/problem-detail.html | — |
| [contest/contest-list-tabs.html](../templates/contest/contest-list-tabs.html) | tabs-base.html | — |
| [contest/contest-tabs.html](../templates/contest/contest-tabs.html) | tabs-base.html | POST, CSRF |
| [contest/contest.html](../templates/contest/contest.html) | common-content.html, contest/contest-tabs.html, contest/media-js.html, comments/media-js.html, comments/lazy-load-js.html, comments/media-css.html, comments/list.html | JS, jQuery, POST, CSRF, Martor, cache, Markdown |
| [contest/create-announcement.html](../templates/contest/create-announcement.html) | base.html | JS, POST, CSRF |
| [contest/create.html](../templates/contest/create.html) | contest/edit.html | — |
| [contest/edit.html](../templates/contest/edit.html) | base.html, leave-warning.html | JS, jQuery, Ajax, POST, CSRF, Select2 |
| [contest/list.html](../templates/contest/list.html) | common-content.html, contest/contest-list-tabs.html, list-pages.html | JS, jQuery, POST, CSRF |
| [contest/media-css.html](../templates/contest/media-css.html) | — | — |
| [contest/media-icpc-css.html](../templates/contest/media-icpc-css.html) | — | — |
| [contest/media-js.html](../templates/contest/media-js.html) | — | JS, jQuery |
| [contest/moss.html](../templates/contest/moss.html) | common-content.html, contest/contest-tabs.html | JS, jQuery, POST, CSRF |
| [contest/official-ranking-table.html](../templates/contest/official-ranking-table.html) | — | — |
| [contest/official-ranking.html](../templates/contest/official-ranking.html) | contest/ranking.html | — |
| [contest/prepare-data.html](../templates/contest/prepare-data.html) | base.html | JS, jQuery, POST, CSRF |
| [contest/preview.html](../templates/contest/preview.html) | — | toán, Markdown |
| [contest/private.html](../templates/contest/private.html) | base.html | — |
| [contest/ranking-table.html](../templates/contest/ranking-table.html) | user/base-users-table.html | POST, CSRF, cache |
| [contest/ranking.html](../templates/contest/ranking.html) | user/base-users.html, contest/contest-tabs.html, contest/media-icpc-css.html, contest/media-css.html, contest/media-js.html | JS, jQuery, Ajax, CSRF, Select2, storage, compress |
| [contest/stats.html](../templates/contest/stats.html) | common-content.html, contest/contest-tabs.html, stats/media-js.html, contest/media-js.html | JS, jQuery, compress |
| [contest/tag-ajax.html](../templates/contest/tag-ajax.html) | contest/tag-title.html | Markdown |
| [contest/tag-title.html](../templates/contest/tag-title.html) | — | — |
| [contest/tag.html](../templates/contest/tag.html) | base.html, contest/tag-title.html, contest/tag-ajax.html | — |
| [default-preview.html](../templates/default-preview.html) | — | Markdown |
| [error.html](../templates/error.html) | — | — |
| [extra_js.html](../templates/extra_js.html) | — | — |
| [flatpage-preview.html](../templates/flatpage-preview.html) | — | toán, Markdown |
| [flatpages/admin_link.html](../templates/flatpages/admin_link.html) | — | — |
| [flatpages/default.html](../templates/flatpages/default.html) | base.html, flatpages/admin_link.html, mathjax-load.html | toán, cache, Markdown |
| [flatpages/markdown.html](../templates/flatpages/markdown.html) | base.html, flatpages/admin_link.html | Markdown |
| [flatpages/markdown_math.html](../templates/flatpages/markdown_math.html) | flatpages/markdown.html, mathjax-load.html | toán, Markdown |
| [generic-message.html](../templates/generic-message.html) | base.html | — |
| [home.html](../templates/home.html) | blog/list.html | JS |
| [leave-warning.html](../templates/leave-warning.html) | — | JS, jQuery |
| [license-preview.html](../templates/license-preview.html) | — | Markdown |
| [license.html](../templates/license.html) | common-content.html | cache, Markdown |
| [list-pages.html](../templates/list-pages.html) | — | — |
| [magazine.html](../templates/magazine.html) | base.html | — |
| [mathjax-load.html](../templates/mathjax-load.html) | — | JS, jQuery, toán |
| [messages.html](../templates/messages.html) | — | — |
| [misc_config/edit.html](../templates/misc_config/edit.html) | base.html | POST, CSRF |
| [newsletter/common.html](../templates/newsletter/common.html) | — | — |
| [newsletter/message/message.html](../templates/newsletter/message/message.html) | — | — |
| [newsletter/message/message.txt](../templates/newsletter/message/message.txt) | — | — |
| [newsletter/message/message_subject.txt](../templates/newsletter/message/message_subject.txt) | — | — |
| [newsletter/message/subscribe.html](../templates/newsletter/message/subscribe.html) | — | — |
| [newsletter/message/subscribe.txt](../templates/newsletter/message/subscribe.txt) | — | — |
| [newsletter/message/subscribe_subject.txt](../templates/newsletter/message/subscribe_subject.txt) | — | — |
| [newsletter/message/unsubscribe.html](../templates/newsletter/message/unsubscribe.html) | — | — |
| [newsletter/message/unsubscribe.txt](../templates/newsletter/message/unsubscribe.txt) | — | — |
| [newsletter/message/unsubscribe_subject.txt](../templates/newsletter/message/unsubscribe_subject.txt) | — | — |
| [newsletter/message/update.html](../templates/newsletter/message/update.html) | — | — |
| [newsletter/message/update.txt](../templates/newsletter/message/update.txt) | — | — |
| [newsletter/message/update_subject.txt](../templates/newsletter/message/update_subject.txt) | — | — |
| [newsletter/newsletter_detail.html](../templates/newsletter/newsletter_detail.html) | base.html | — |
| [newsletter/newsletter_list.html](../templates/newsletter/newsletter_list.html) | base.html | POST, CSRF |
| [newsletter/submission_archive.html](../templates/newsletter/submission_archive.html) | base.html | — |
| [newsletter/subscription_activate.html](../templates/newsletter/subscription_activate.html) | base.html | POST, CSRF |
| [newsletter/subscription_subscribe.html](../templates/newsletter/subscription_subscribe.html) | base.html | POST, CSRF |
| [newsletter/subscription_subscribe_activated.html](../templates/newsletter/subscription_subscribe_activated.html) | base.html | — |
| [newsletter/subscription_subscribe_email_sent.html](../templates/newsletter/subscription_subscribe_email_sent.html) | base.html | — |
| [newsletter/subscription_subscribe_user.html](../templates/newsletter/subscription_subscribe_user.html) | base.html | POST, CSRF |
| [newsletter/subscription_unsubscribe.html](../templates/newsletter/subscription_unsubscribe.html) | base.html | POST, CSRF |
| [newsletter/subscription_unsubscribe_activated.html](../templates/newsletter/subscription_unsubscribe_activated.html) | newsletter/common.html | — |
| [newsletter/subscription_unsubscribe_email_sent.html](../templates/newsletter/subscription_unsubscribe_email_sent.html) | newsletter/common.html | — |
| [newsletter/subscription_unsubscribe_user.html](../templates/newsletter/subscription_unsubscribe_user.html) | newsletter/common.html | POST, CSRF |
| [newsletter/subscription_update.html](../templates/newsletter/subscription_update.html) | newsletter/common.html | POST, CSRF |
| [newsletter/subscription_update_activated.html](../templates/newsletter/subscription_update_activated.html) | newsletter/common.html | — |
| [newsletter/subscription_update_email_sent.html](../templates/newsletter/subscription_update_email_sent.html) | newsletter/common.html | — |
| [notification/list.html](../templates/notification/list.html) | base.html, list-pages.html | JS, jQuery |
| [organization/contest-list.html](../templates/organization/contest-list.html) | contest/list.html, organization/tabs.html | — |
| [organization/create-limit-error.html](../templates/organization/create-limit-error.html) | generic-message.html | Markdown |
| [organization/edit.html](../templates/organization/edit.html) | base.html | JS, jQuery, POST, CSRF |
| [organization/home.html](../templates/organization/home.html) | base.html, blog/media-js.html, organization/tabs.html, blog/blog-post.html, list-pages.html, mathjax-load.html | JS, jQuery, POST, CSRF, toán, cache, Markdown |
| [organization/list-tabs.html](../templates/organization/list-tabs.html) | user/user-list-tabs.html | — |
| [organization/list.html](../templates/organization/list.html) | base.html, organization/list-tabs.html, list-pages.html | JS, jQuery, CSRF |
| [organization/new.html](../templates/organization/new.html) | base.html | POST, CSRF |
| [organization/preview.html](../templates/organization/preview.html) | — | toán, Markdown |
| [organization/problem-list.html](../templates/organization/problem-list.html) | problem/list.html, organization/tabs.html | — |
| [organization/quota-error.html](../templates/organization/quota-error.html) | base.html | — |
| [organization/requests/detail.html](../templates/organization/requests/detail.html) | base.html | — |
| [organization/requests/log.html](../templates/organization/requests/log.html) | base.html, organization/requests/tabs.html | — |
| [organization/requests/pending.html](../templates/organization/requests/pending.html) | base.html, messages.html, organization/requests/tabs.html | POST, CSRF |
| [organization/requests/request.html](../templates/organization/requests/request.html) | base.html | JS, jQuery, POST, CSRF |
| [organization/requests/tabs.html](../templates/organization/requests/tabs.html) | — | — |
| [organization/submission-list.html](../templates/organization/submission-list.html) | submission/list.html, organization/tabs.html | — |
| [organization/tabs.html](../templates/organization/tabs.html) | — | — |
| [organization/usage.html](../templates/organization/usage.html) | base.html, stats/media-js.html, organization/tabs.html, messages.html, list-pages.html | JS, jQuery, CSRF, Select2 |
| [organization/users-table.html](../templates/organization/users-table.html) | user/users-table.html | POST, CSRF |
| [organization/users.html](../templates/organization/users.html) | user/base-users.html, organization/tabs.html, organization/users-table.html | JS, jQuery, Select2 |
| [problem/clone.html](../templates/problem/clone.html) | base.html | POST, CSRF |
| [problem/comments-tab.html](../templates/problem/comments-tab.html) | comments/media-js.html, comments/list.html | Markdown |
| [problem/comments.html](../templates/problem/comments.html) | common-content.html, comments/media-css.html, comments/media-js.html, comments/list.html | Markdown |
| [problem/confirm_delete.html](../templates/problem/confirm_delete.html) | base.html | POST, CSRF |
| [problem/create.html](../templates/problem/create.html) | problem/editor.html | POST, CSRF |
| [problem/data.html](../templates/problem/data.html) | base.html, leave-warning.html | JS, jQuery, POST, CSRF, Select2, Markdown |
| [problem/deleted.html](../templates/problem/deleted.html) | base.html | — |
| [problem/editor.html](../templates/problem/editor.html) | base.html, leave-warning.html | JS, jQuery, Ajax, POST, CSRF, Select2 |
| [problem/editorial-comments-tab.html](../templates/problem/editorial-comments-tab.html) | comments/media-js.html, comments/list.html | — |
| [problem/editorial.html](../templates/problem/editorial.html) | common-content.html, comments/media-js.html, comments/lazy-load-js.html, comments/media-css.html, comments/list.html, mathjax-load.html | Martor, toán, Markdown |
| [problem/import-polygon.html](../templates/problem/import-polygon.html) | base.html | JS, jQuery, POST, CSRF, Select2 |
| [problem/list.html](../templates/problem/list.html) | common-content.html, problem/problem-list-tabs.html, list-pages.html, problem/search-form.html | JS, jQuery, CSRF, Select2, compress |
| [problem/manage_submission.html](../templates/problem/manage_submission.html) | base.html, messages.html | JS, jQuery, POST, CSRF, Select2 |
| [problem/preview.html](../templates/problem/preview.html) | — | toán, Markdown |
| [problem/problem-detail.html](../templates/problem/problem-detail.html) | — | cache, Markdown |
| [problem/problem-list-tabs.html](../templates/problem/problem-list-tabs.html) | tabs-base.html | — |
| [problem/problem.html](../templates/problem/problem.html) | common-content.html, comments/media-css.html, comments/media-js.html, comments/lazy-load-js.html, problem/submit-js.html, problem/problem-detail.html, problem/submit-form.html, comments/list.html | JS, jQuery, Martor, cache |
| [problem/raw.html](../templates/problem/raw.html) | — | JS, toán, Markdown |
| [problem/search-form.html](../templates/problem/search-form.html) | — | JS, jQuery |
| [problem/submission-diff.html](../templates/problem/submission-diff.html) | common-content.html | JS, jQuery |
| [problem/submit-form.html](../templates/problem/submit-form.html) | — | POST, CSRF, Ace |
| [problem/submit-js.html](../templates/problem/submit-js.html) | — | JS, jQuery, Ace, Select2, storage, compress |
| [problem/submit.html](../templates/problem/submit.html) | base.html, problem/submit-js.html, problem/submit-form.html | — |
| [problem/suggest-list.html](../templates/problem/suggest-list.html) | problem/list.html, problem/problem-list-tabs.html | — |
| [problem/type-group-editor.html](../templates/problem/type-group-editor.html) | base.html, leave-warning.html | JS, jQuery, POST, CSRF |
| [problem/yaml.html](../templates/problem/yaml.html) | base.html | JS, jQuery, compress |
| [registration/activate.html](../templates/registration/activate.html) | base.html | — |
| [registration/activation_complete.html](../templates/registration/activation_complete.html) | base.html | — |
| [registration/activation_email.html](../templates/registration/activation_email.html) | — | — |
| [registration/activation_email.txt](../templates/registration/activation_email.txt) | — | — |
| [registration/activation_email_subject.txt](../templates/registration/activation_email_subject.txt) | — | — |
| [registration/login.html](../templates/registration/login.html) | base.html, registration/oauth.html | POST, CSRF |
| [registration/logout.html](../templates/registration/logout.html) | base.html | — |
| [registration/oauth.html](../templates/registration/oauth.html) | — | — |
| [registration/password_change_done.html](../templates/registration/password_change_done.html) | base.html | — |
| [registration/password_change_form.html](../templates/registration/password_change_form.html) | base.html | POST, CSRF, Markdown |
| [registration/password_reset.html](../templates/registration/password_reset.html) | base.html | POST, CSRF |
| [registration/password_reset_complete.html](../templates/registration/password_reset_complete.html) | base.html | — |
| [registration/password_reset_confirm.html](../templates/registration/password_reset_confirm.html) | base.html | POST, CSRF |
| [registration/password_reset_done.html](../templates/registration/password_reset_done.html) | base.html | — |
| [registration/password_reset_email.html](../templates/registration/password_reset_email.html) | — | — |
| [registration/password_reset_email.txt](../templates/registration/password_reset_email.txt) | — | — |
| [registration/password_reset_subject.txt](../templates/registration/password_reset_subject.txt) | — | — |
| [registration/profile_creation.html](../templates/registration/profile_creation.html) | base.html | JS, jQuery, POST, CSRF |
| [registration/registration_closed.html](../templates/registration/registration_closed.html) | base.html | — |
| [registration/registration_complete.html](../templates/registration/registration_complete.html) | base.html | — |
| [registration/registration_form.html](../templates/registration/registration_form.html) | base.html, timezone/media-css.html, timezone/media-js.html, registration/oauth.html | JS, jQuery, POST, CSRF, Markdown |
| [registration/totp_disable.html](../templates/registration/totp_disable.html) | base.html | POST, CSRF |
| [registration/totp_enable.html](../templates/registration/totp_enable.html) | common-content.html | JS, jQuery, POST, CSRF |
| [registration/two_factor_auth.html](../templates/registration/two_factor_auth.html) | base.html, user/webauthn-helpers.js | JS, jQuery, Ajax, POST, CSRF |
| [registration/username_select.html](../templates/registration/username_select.html) | base.html | JS, jQuery, POST, CSRF |
| [runtime-version-fragment.html](../templates/runtime-version-fragment.html) | — | — |
| [site-logo-fragment.html](../templates/site-logo-fragment.html) | — | — |
| [solution-preview.html](../templates/solution-preview.html) | — | toán, Markdown |
| [stats/media-js.html](../templates/stats/media-js.html) | — | JS |
| [status/judge-status-table.html](../templates/status/judge-status-table.html) | — | — |
| [status/judge-status.html](../templates/status/judge-status.html) | base.html, status/media-js.html, status/media-css.html, status/status-tabs.html, status/judge-status-table.html | — |
| [status/language-list.html](../templates/status/language-list.html) | base.html, status/status-tabs.html | cache, Markdown |
| [status/media-css.html](../templates/status/media-css.html) | — | — |
| [status/media-js.html](../templates/status/media-js.html) | — | JS, jQuery, Ajax |
| [status/oj-status.html](../templates/status/oj-status.html) | base.html, stats/media-js.html, contest/media-js.html, status/media-css.html, status/status-tabs.html | JS, jQuery, Ajax, compress |
| [status/status-tabs.html](../templates/status/status-tabs.html) | tabs-base.html | — |
| [status/versions.html](../templates/status/versions.html) | base.html, status/status-tabs.html | — |
| [submission/info-base.html](../templates/submission/info-base.html) | base.html | — |
| [submission/internal-error-message.html](../templates/submission/internal-error-message.html) | — | — |
| [submission/list.html](../templates/submission/list.html) | common-content.html, submission/submission-list-tabs.html, list-pages.html, submission/row.html | JS, jQuery, Ajax, toán, Select2, sự kiện, compress |
| [submission/row.html](../templates/submission/row.html) | — | — |
| [submission/source-diff.html](../templates/submission/source-diff.html) | base.html | JS, jQuery, compress |
| [submission/source.html](../templates/submission/source.html) | submission/info-base.html | JS, jQuery, POST, CSRF, compress |
| [submission/status-testcases.html](../templates/submission/status-testcases.html) | submission/internal-error-message.html | — |
| [submission/status.html](../templates/submission/status.html) | submission/info-base.html, submission/status-testcases.html | JS, jQuery, Ajax, POST, CSRF, sự kiện, compress |
| [submission/submission-list-tabs.html](../templates/submission/submission-list-tabs.html) | tabs-base.html | — |
| [tabs-base.html](../templates/tabs-base.html) | — | — |
| [tag/assign.html](../templates/tag/assign.html) | base.html | JS, jQuery, POST, CSRF, Select2 |
| [tag/comments-tab.html](../templates/tag/comments-tab.html) | comments/media-js.html, comments/list.html | — |
| [tag/create.html](../templates/tag/create.html) | base.html | POST, CSRF |
| [tag/list.html](../templates/tag/list.html) | common-content.html, tag/tag-list-tabs.html, list-pages.html, tag/search-form.html | JS, jQuery |
| [tag/problem.html](../templates/tag/problem.html) | base.html, comments/media-css.html, comments/media-js.html, comments/lazy-load-js.html, comments/list.html, mathjax-load.html | Martor, toán |
| [tag/search-form.html](../templates/tag/search-form.html) | — | JS, jQuery, Select2 |
| [tag/tag-list-tabs.html](../templates/tag/tag-list-tabs.html) | tabs-base.html | — |
| [task_status.html](../templates/task_status.html) | — | JS, jQuery |
| [ticket/action.html](../templates/ticket/action.html) | — | avatar |
| [ticket/edit-notes.html](../templates/ticket/edit-notes.html) | — | POST, CSRF |
| [ticket/list.html](../templates/ticket/list.html) | base.html, list-pages.html, ticket/row.html | JS, jQuery, Ajax, CSRF, Select2, sự kiện, storage, avatar |
| [ticket/message.html](../templates/ticket/message.html) | ticket/action.html | avatar, Markdown |
| [ticket/new.html](../templates/ticket/new.html) | base.html | POST, CSRF |
| [ticket/new_issue.html](../templates/ticket/new_issue.html) | ticket/new.html | — |
| [ticket/new_problem.html](../templates/ticket/new_problem.html) | ticket/new.html | — |
| [ticket/preview.html](../templates/ticket/preview.html) | — | toán, Markdown |
| [ticket/row.html](../templates/ticket/row.html) | — | — |
| [ticket/ticket.html](../templates/ticket/ticket.html) | base.html, ticket/message.html, mathjax-load.html | JS, jQuery, Ajax, POST, CSRF, Ace, Martor, toán, sự kiện, storage, avatar |
| [time-remaining-fragment.html](../templates/time-remaining-fragment.html) | — | — |
| [timezone/media-css.html](../templates/timezone/media-css.html) | — | compress |
| [timezone/media-js.html](../templates/timezone/media-js.html) | — | JS, jQuery, compress |
| [urlshortener/confirm_delete.html](../templates/urlshortener/confirm_delete.html) | base.html, urlshortener/tabs.html | POST, CSRF |
| [urlshortener/detail.html](../templates/urlshortener/detail.html) | base.html, urlshortener/tabs.html | JS |
| [urlshortener/form.html](../templates/urlshortener/form.html) | base.html, urlshortener/tabs.html, leave-warning.html | POST, CSRF |
| [urlshortener/list.html](../templates/urlshortener/list.html) | base.html, urlshortener/tabs.html, list-pages.html | JS |
| [urlshortener/tabs.html](../templates/urlshortener/tabs.html) | tabs-base.html | — |
| [user/ban.html](../templates/user/ban.html) | base.html | POST, CSRF |
| [user/base-users-table.html](../templates/user/base-users-table.html) | — | — |
| [user/base-users.html](../templates/user/base-users.html) | common-content.html, list-pages.html | JS, jQuery, Select2, avatar |
| [user/blog.html](../templates/user/blog.html) | base.html, blog/media-js.html, user/user-tabs.html, blog/blog-post.html, list-pages.html, mathjax-load.html | toán |
| [user/comment.html](../templates/user/comment.html) | base.html, comments/base-media-js.html, user/user-tabs.html, list-pages.html, mathjax-load.html | JS, jQuery, POST, CSRF, toán, avatar, Markdown |
| [user/contrib-list.html](../templates/user/contrib-list.html) | user/base-users.html, user/user-list-tabs.html, user/contrib-table.html | JS, jQuery, Select2, avatar |
| [user/contrib-table.html](../templates/user/contrib-table.html) | user/base-users-table.html | — |
| [user/edit-profile.html](../templates/user/edit-profile.html) | user/user-base.html, timezone/media-css.html, timezone/media-js.html, user/webauthn-helpers.js, user/user-tabs.html | JS, jQuery, Ajax, POST, CSRF, Ace, avatar |
| [user/link-list.html](../templates/user/link-list.html) | — | — |
| [user/list.html](../templates/user/list.html) | user/base-users.html, user/user-list-tabs.html, user/users-table.html | — |
| [user/pp-row.html](../templates/user/pp-row.html) | — | — |
| [user/pp-table-body.html](../templates/user/pp-table-body.html) | user/pp-row.html | — |
| [user/prepare-data.html](../templates/user/prepare-data.html) | base.html | JS, jQuery, POST, CSRF |
| [user/preview.html](../templates/user/preview.html) | — | toán, Markdown |
| [user/rating.html](../templates/user/rating.html) | — | — |
| [user/user-about.html](../templates/user/user-about.html) | user/user-base.html, user/user-tabs.html, mathjax-load.html | JS, jQuery, toán, cache, Markdown |
| [user/user-base.html](../templates/user/user-base.html) | base.html | avatar |
| [user/user-list-tabs.html](../templates/user/user-list-tabs.html) | tabs-base.html | — |
| [user/user-problems.html](../templates/user/user-problems.html) | user/user-base.html, user/user-tabs.html, user/pp-table-body.html | JS, jQuery |
| [user/user-tabs.html](../templates/user/user-tabs.html) | tabs-base.html | — |
| [user/users-table.html](../templates/user/users-table.html) | user/base-users-table.html | — |
| [user/webauthn-helpers.js](../templates/user/webauthn-helpers.js) | — | — |
| [widgets/select_all.html](../templates/widgets/select_all.html) | — | JS, jQuery |
