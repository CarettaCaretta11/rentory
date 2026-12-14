"""Organization endpoints. Owner: Son. See docs/tasks/son.md."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.auth.deps import CurrentSession, CurrentUser
from app.core.db import DbSession
from app.core.time import to_kst, utcnow
from app.orgs import termination
from app.orgs.bookmarks import add_bookmark, delete_bookmark, list_bookmarks
from app.orgs.deps import require_org_role, require_platform_admin, require_provider_role
from app.orgs.members import (
    accept_invitation,
    cancel_invitation,
    change_member_role,
    decline_invitation,
    invite,
    list_invitations,
    list_members,
    my_invitations,
    remove_member,
)
from app.orgs.models import (
    CAN_BORROW,
    ApplicationStatus,
    Membership,
    Organization,
    OrgApplication,
    Role,
)
from app.orgs.ownership import (
    accept_offer,
    cancel_offer,
    decline_offer,
    my_offers,
    offer_ownership,
    pending_transfer,
)
from app.orgs.provider_settings import (
    add_closure_day,
    provider_two_factor,
    provider_visibility,
    remove_closure_day,
    set_provider_two_factor,
    set_provider_visibility,
)
from app.orgs.schemas import (
    ApplicationForReviewOut,
    ApplicationIn,
    ApplicationOut,
    BookmarkIn,
    BookmarkOut,
    BookmarkPage,
    ClosureDayAdded,
    ClosureDayIn,
    Counter,
    CounterUpdate,
    InvitationCreate,
    InvitationForMe,
    InvitationOut,
    LendingPolicyConflictResponse,
    LendingPolicyUpdate,
    LendingPolicyVersionOut,
    Member,
    MemberRoleChange,
    MyOrgOut,
    OrgOut,
    OwnershipOffer,
    OwnershipOfferForMe,
    OwnershipTransferOut,
    ProviderTwoFactor,
    ProviderTwoFactorOut,
    ProviderVisibility,
    ProviderVisibilityOut,
    RejectApplicationIn,
    StaffAdd,
    StaffMember,
    StaffRoleChange,
    TerminationCheck,
    TerminationIn,
    TerminationOut,
)
from app.orgs.service import (
    approve_application,
    cancel_application,
    current_lending_policy,
    get_closure_days,
    get_counter,
    lending_policy_history,
    list_applications_for_review,
    list_my_applications,
    list_my_memberships,
    reject_application,
    save_counter,
    save_lending_policy,
    submit_application,
)
from app.orgs.staff import add_staff, change_role, list_staff, remove_staff

router = APIRouter(prefix="/orgs", tags=["orgs"])
provider_router = APIRouter(prefix="/providers", tags=["providers"])
admin_router = APIRouter(
    prefix="/admin", tags=["platform admin"], dependencies=[Depends(require_platform_admin)]
)


@router.get("/mine", response_model=list[MyOrgOut])
def my_orgs(user: CurrentUser, db: DbSession) -> list[MyOrgOut]:
    return [
        MyOrgOut(org=OrgOut.model_validate(org), role=role)
        for org, role in list_my_memberships(db, user.id)
    ]


@router.post("/applications", response_model=ApplicationOut, status_code=status.HTTP_201_CREATED)
def apply_for_org(data: ApplicationIn, user: CurrentUser, db: DbSession) -> OrgApplication:
    application = submit_application(db, user, data)
    db.commit()
    return application


@router.get("/applications/mine", response_model=list[ApplicationOut])
def my_applications(user: CurrentUser, db: DbSession) -> list[OrgApplication]:
    return list_my_applications(db, user.id)


@router.post("/applications/{application_id}/cancel", response_model=ApplicationOut)
def cancel_my_application(application_id: int, user: CurrentUser, db: DbSession) -> OrgApplication:
    application = cancel_application(db, user.id, application_id)
    db.commit()
    return application


# Invitations for the logged-in account's email (S3, BR-ORG-03). Opening the list joins
# nothing; only an explicit accept does.
@router.get("/invitations/mine", response_model=list[InvitationForMe])
def invitations_for_me(user: CurrentUser, db: DbSession) -> list[InvitationForMe]:
    return my_invitations(db, user)


@router.post("/invitations/{invitation_id}/accept", response_model=MyOrgOut)
def accept(invitation_id: int, user: CurrentUser, db: DbSession) -> MyOrgOut:
    """409 if it was cancelled, replaced, expired or already used, if the organization is no
    longer active, if the inviter lost the right to invite with this role, or under BR-03."""
    membership = accept_invitation(db, user, invitation_id)
    db.commit()
    org = db.get(Organization, membership.organization_id)
    return MyOrgOut(org=OrgOut.model_validate(org), role=membership.role)


@router.post("/invitations/{invitation_id}/decline", status_code=status.HTTP_204_NO_CONTENT)
def decline(invitation_id: int, user: CurrentUser, db: DbSession) -> None:
    decline_invitation(db, user, invitation_id)
    db.commit()


@router.get("/ownership-transfers/mine", response_model=list[OwnershipOfferForMe])
def ownership_offers_for_me(user: CurrentUser, db: DbSession) -> list[OwnershipOfferForMe]:
    return my_offers(db, user)


@router.post("/ownership-transfers/{transfer_id}/accept", response_model=MyOrgOut)
def accept_ownership(
    transfer_id: int, user: CurrentUser, sess: CurrentSession, db: DbSession
) -> MyOrgOut:
    """Needs re-auth (action org.owner.accept, target the offer id). The previous Owner becomes
    an Admin. 409 if the offer is no longer pending, the organization isn't active, or the
    person who offered it is no longer the Owner."""
    membership = accept_offer(db, sess, user, transfer_id)
    db.commit()
    org = db.get(Organization, membership.organization_id)
    return MyOrgOut(org=OrgOut.model_validate(org), role=membership.role)


@router.post("/ownership-transfers/{transfer_id}/decline", status_code=status.HTTP_204_NO_CONTENT)
def decline_ownership(transfer_id: int, user: CurrentUser, db: DbSession) -> None:
    decline_offer(db, user, transfer_id)
    db.commit()


# Members and invitations of a group (S3, BR-ACCESS-01). The Owner and Admins manage them; an
# Admin only for Editors and Viewers. Role changes and removals need re-auth: action
# org.member.role / org.member.remove with target "<org id>:<user id>".
ManagerMembership = Annotated[Membership, Depends(require_org_role(Role.OWNER, Role.ADMIN))]


@router.get("/{org_id}/members", response_model=list[Member])
def members(org_id: int, _: ManagerMembership, db: DbSession) -> list[Member]:
    return list_members(db, org_id)


@router.patch("/{org_id}/members/{user_id}", response_model=Member)
def member_role(
    org_id: int,
    user_id: int,
    data: MemberRoleChange,
    actor: ManagerMembership,
    sess: CurrentSession,
    db: DbSession,
) -> Member:
    """Their open reservations pass to the Owner when they become a Viewer."""
    changed = change_member_role(db, sess, org_id, actor, user_id, data.role)
    db.commit()
    return changed


@router.delete("/{org_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def member_remove(
    org_id: int, user_id: int, actor: ManagerMembership, sess: CurrentSession, db: DbSession
) -> None:
    """Their open reservations pass to the Owner."""
    remove_member(db, sess, org_id, actor, user_id)
    db.commit()


@router.get("/{org_id}/invitations", response_model=list[InvitationOut])
def invitations(org_id: int, _: ManagerMembership, db: DbSession) -> list[InvitationOut]:
    return list_invitations(db, org_id)


@router.post(
    "/{org_id}/invitations", response_model=InvitationOut, status_code=status.HTTP_201_CREATED
)
def invite_member(
    org_id: int, data: InvitationCreate, actor: ManagerMembership, db: DbSession
) -> InvitationOut:
    """Emails the invitation; a new one to the same address replaces the previous one.
    409 if they are already a member, 429 past 3 per hour or within 60 s of the last one."""
    created = invite(db, org_id, actor, data.email, data.role)
    db.commit()
    return created


@router.post("/{org_id}/invitations/{invitation_id}/cancel", status_code=status.HTTP_204_NO_CONTENT)
def cancel_invite(org_id: int, invitation_id: int, actor: ManagerMembership, db: DbSession) -> None:
    cancel_invitation(db, org_id, actor, invitation_id)
    db.commit()


# Ownership transfer (S7). Only the Owner offers or cancels; Admins see the pending offer.
@router.get("/{org_id}/ownership-transfer", response_model=OwnershipTransferOut | None)
def ownership_transfer(
    org_id: int, _: ManagerMembership, db: DbSession
) -> OwnershipTransferOut | None:
    return pending_transfer(db, org_id)


@router.post(
    "/{org_id}/ownership-transfer",
    response_model=OwnershipTransferOut,
    status_code=status.HTTP_201_CREATED,
)
def offer_ownership_route(
    org_id: int,
    data: OwnershipOffer,
    actor: ManagerMembership,
    sess: CurrentSession,
    db: DbSession,
) -> OwnershipTransferOut:
    """Needs re-auth (action org.owner.transfer, target "<org id>:<user id>"). Replaces any
    pending offer."""
    created = offer_ownership(db, sess, org_id, actor, data.user_id)
    db.commit()
    return created


@router.post("/{org_id}/ownership-transfer/cancel", status_code=status.HTTP_204_NO_CONTENT)
def cancel_ownership_offer(org_id: int, actor: ManagerMembership, db: DbSession) -> None:
    cancel_offer(db, org_id, actor)
    db.commit()


@admin_router.get("/applications", response_model=list[ApplicationForReviewOut])
def applications_for_review(
    db: DbSession,
    status_filter: Annotated[ApplicationStatus, Query(alias="status")] = ApplicationStatus.PENDING,
) -> list[OrgApplication]:
    return list_applications_for_review(db, status_filter)


# TODO(Son): require D4
@admin_router.post("/applications/{application_id}/approve", response_model=ApplicationForReviewOut)
def approve(application_id: int, user: CurrentUser, db: DbSession) -> OrgApplication:
    application = approve_application(db, user, application_id)
    db.commit()
    return application


@admin_router.post("/applications/{application_id}/reject", response_model=ApplicationForReviewOut)
def reject(
    application_id: int, data: RejectApplicationIn, user: CurrentUser, db: DbSession
) -> OrgApplication:
    application = reject_application(db, user, application_id, data.reason)
    db.commit()
    return application


# Operators read the policy they enforce; only the Provider Admin changes it (BR-ACCESS-02).
@provider_router.get(
    "/{provider_id}/lending-policy",
    response_model=LendingPolicyVersionOut,
    dependencies=[Depends(require_provider_role())],
)
def lending_policy(provider_id: int, db: DbSession) -> LendingPolicyVersionOut:
    return current_lending_policy(db, provider_id)


@provider_router.get(
    "/{provider_id}/lending-policy/history",
    response_model=list[LendingPolicyVersionOut],
    dependencies=[Depends(require_provider_role())],
)
def lending_policy_versions(provider_id: int, db: DbSession) -> list[LendingPolicyVersionOut]:
    return lending_policy_history(db, provider_id)


@provider_router.put(
    "/{provider_id}/lending-policy",
    response_model=LendingPolicyVersionOut,
    dependencies=[Depends(require_provider_role(Role.PROVIDER_ADMIN))],
    responses={409: {"model": LendingPolicyConflictResponse, "description": "Stale version"}},
)
def update_lending_policy(
    provider_id: int, data: LendingPolicyUpdate, user: CurrentUser, db: DbSession
) -> LendingPolicyVersionOut:
    saved = save_lending_policy(db, provider_id, user, data)
    db.commit()
    return saved


@provider_router.get(
    "/{provider_id}/counter",
    response_model=Counter | None,
    dependencies=[Depends(require_provider_role())],
)
def counter(provider_id: int, db: DbSession) -> Counter | None:
    """None until a Provider Admin sets one; until then the provider can't take reservations."""
    return get_counter(db, provider_id)


@provider_router.put(
    "/{provider_id}/counter",
    response_model=Counter,
    dependencies=[Depends(require_provider_role(Role.PROVIDER_ADMIN))],
)
def update_counter(
    provider_id: int, data: CounterUpdate, user: CurrentUser, db: DbSession
) -> Counter:
    saved = save_counter(db, provider_id, user, data)
    db.commit()
    return saved


# Closure days and visibility (S4). Staff read them; only the Provider Admin changes them.
@provider_router.get(
    "/{provider_id}/closure-days",
    response_model=list[date],
    dependencies=[Depends(require_provider_role())],
)
def closure_days(provider_id: int, db: DbSession) -> list[date]:
    """Today's and later closure days (KST), soonest first."""
    return get_closure_days(db, provider_id, since=to_kst(utcnow()).date())


@provider_router.post(
    "/{provider_id}/closure-days",
    response_model=ClosureDayAdded,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_provider_role(Role.PROVIDER_ADMIN))],
)
def create_closure_day(
    provider_id: int, data: ClosureDayIn, user: CurrentUser, db: DbSession
) -> ClosureDayAdded:
    """409 if the day is already closed or items are due back that day (BR-RES-02).
    Reservations not yet picked up that start or end that day are listed and their person in
    charge is notified."""
    added = add_closure_day(db, provider_id, user, data.day)
    db.commit()
    return added


@provider_router.delete(
    "/{provider_id}/closure-days/{day}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_provider_role(Role.PROVIDER_ADMIN))],
)
def delete_closure_day(provider_id: int, day: date, db: DbSession) -> None:
    remove_closure_day(db, provider_id, day)
    db.commit()


@provider_router.get(
    "/{provider_id}/visibility",
    response_model=ProviderVisibilityOut,
    dependencies=[Depends(require_provider_role())],
)
def visibility(provider_id: int, db: DbSession) -> ProviderVisibilityOut:
    return provider_visibility(db, provider_id)


@provider_router.put(
    "/{provider_id}/visibility",
    response_model=ProviderVisibilityOut,
    dependencies=[Depends(require_provider_role(Role.PROVIDER_ADMIN))],
)
def update_visibility(
    provider_id: int, data: ProviderVisibility, db: DbSession
) -> ProviderVisibilityOut:
    """Publishing needs an active provider with a counter (409 otherwise). Unpublishing only
    blocks new browsing and reservations (BR-ORG-01)."""
    saved = set_provider_visibility(db, provider_id, data.is_public)
    db.commit()
    return saved


# Two-factor requirement for staff (S6). Only the Provider Admin sees and changes it; changing it
# needs re-auth: action provider.require_totp with target "<provider id>".
@provider_router.get(
    "/{provider_id}/two-factor",
    response_model=ProviderTwoFactorOut,
    dependencies=[Depends(require_provider_role(Role.PROVIDER_ADMIN))],
)
def two_factor_policy(provider_id: int, db: DbSession) -> ProviderTwoFactorOut:
    return provider_two_factor(db, provider_id)


@provider_router.put(
    "/{provider_id}/two-factor",
    response_model=ProviderTwoFactorOut,
    dependencies=[Depends(require_provider_role(Role.PROVIDER_ADMIN))],
)
def update_two_factor_policy(
    provider_id: int, data: ProviderTwoFactor, sess: CurrentSession, db: DbSession
) -> ProviderTwoFactorOut:
    """409 if switching it on while the admin's own two-factor authentication is off. Staff
    without it are notified and can't use the provider until they set it up."""
    saved = set_provider_two_factor(db, sess, provider_id, data.require)
    db.commit()
    return saved


# Provider staff (S5). Staff can see who is on the team; only the Provider Admin changes it,
# and every change needs re-auth: action provider.staff.add with target "<provider>:<email>",
# provider.staff.role / provider.staff.remove with target "<provider>:<user id>".
@provider_router.get(
    "/{provider_id}/staff",
    response_model=list[StaffMember],
    dependencies=[Depends(require_provider_role())],
)
def staff(provider_id: int, db: DbSession) -> list[StaffMember]:
    return list_staff(db, provider_id)


@provider_router.post(
    "/{provider_id}/staff",
    response_model=StaffMember,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_provider_role(Role.PROVIDER_ADMIN))],
)
def staff_add(provider_id: int, data: StaffAdd, sess: CurrentSession, db: DbSession) -> StaffMember:
    """Add an existing account by email. 404 if no active account uses it, 409 if already
    staff. The new member is logged out everywhere so their next login has the role."""
    added = add_staff(db, sess, provider_id, data.email, data.role)
    db.commit()
    return added


@provider_router.patch(
    "/{provider_id}/staff/{user_id}",
    response_model=StaffMember,
    dependencies=[Depends(require_provider_role(Role.PROVIDER_ADMIN))],
)
def staff_role(
    provider_id: int, user_id: int, data: StaffRoleChange, sess: CurrentSession, db: DbSession
) -> StaffMember:
    """409 if this would leave no Provider Admin. Logs the person out everywhere."""
    changed = change_role(db, sess, provider_id, user_id, data.role)
    db.commit()
    return changed


@provider_router.delete(
    "/{provider_id}/staff/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_provider_role(Role.PROVIDER_ADMIN))],
)
def staff_remove(provider_id: int, user_id: int, sess: CurrentSession, db: DbSession) -> None:
    """409 if this would leave no Provider Admin, or an open reservation with nobody who may
    process it (BR-03). Logs the person out everywhere."""
    remove_staff(db, sess, provider_id, user_id)
    db.commit()


# Bookmarks (S9, BR-BOOKMARK-01). Any member sees them; Owner, Admin and Editor change them.
@router.get(
    "/{org_id}/bookmarks",
    response_model=BookmarkPage,
    dependencies=[Depends(require_org_role())],
)
def bookmarks(
    org_id: int,
    db: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    provider_id: Annotated[int | None, Query(gt=0)] = None,
    item_type_id: Annotated[int | None, Query(gt=0)] = None,
) -> BookmarkPage:
    return list_bookmarks(db, org_id, page=page, provider_id=provider_id, item_type_id=item_type_id)


@router.post(
    "/{org_id}/bookmarks",
    response_model=BookmarkOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_org_role(*CAN_BORROW))],
)
def bookmark_add(org_id: int, data: BookmarkIn, user: CurrentUser, db: DbSession) -> BookmarkOut:
    """404 unless the item is public now; 409 if already saved or at the 200 limit."""
    added = add_bookmark(db, org_id, user, data.item_type_id)
    db.commit()
    return added


@router.delete(
    "/{org_id}/bookmarks/{bookmark_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_org_role(*CAN_BORROW))],
)
def bookmark_delete(org_id: int, bookmark_id: int, db: DbSession) -> None:
    delete_bookmark(db, org_id, bookmark_id)
    db.commit()


# Termination (S8). The group's Owner or the provider's Provider Admin; re-auth action
# org.terminate with target "<org id>", plus the name typed to confirm and a reason.
@router.get(
    "/{org_id}/termination-check",
    response_model=TerminationCheck,
    dependencies=[Depends(require_org_role(Role.OWNER))],
)
def group_termination_check(org_id: int, db: DbSession) -> TerminationCheck:
    return termination.check(db, db.get(Organization, org_id))


@router.post(
    "/{org_id}/terminate",
    response_model=TerminationOut,
    dependencies=[Depends(require_org_role(Role.OWNER))],
)
def terminate_group(
    org_id: int, data: TerminationIn, user: CurrentUser, sess: CurrentSession, db: DbSession
) -> TerminationOut:
    """409 listing the loans still out (BR-ORG-01); otherwise cancels reservations before
    pickup, ends invitations and ownership offers, and closes the organization."""
    out = termination.terminate(db, sess, user, org_id, data.reason, data.confirm_name)
    db.commit()
    return out


@provider_router.get(
    "/{provider_id}/termination-check",
    response_model=TerminationCheck,
    dependencies=[Depends(require_provider_role(Role.PROVIDER_ADMIN))],
)
def provider_termination_check(provider_id: int, db: DbSession) -> TerminationCheck:
    return termination.check(db, db.get(Organization, provider_id))


@provider_router.post(
    "/{provider_id}/terminate",
    response_model=TerminationOut,
    dependencies=[Depends(require_provider_role(Role.PROVIDER_ADMIN))],
)
def terminate_provider(
    provider_id: int,
    data: TerminationIn,
    user: CurrentUser,
    sess: CurrentSession,
    db: DbSession,
) -> TerminationOut:
    """409 listing the loans still out (BR-ORG-01); otherwise cancels reservations before
    pickup, unpublishes the provider and closes it."""
    out = termination.terminate(db, sess, user, provider_id, data.reason, data.confirm_name)
    db.commit()
    return out
