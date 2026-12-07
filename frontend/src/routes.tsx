import { createBrowserRouter, Navigate } from 'react-router'
import AppLayout from './layout/AppLayout'
import LoginPage from './features/auth/LoginPage'
import SignupPage from './features/auth/SignupPage'
import ProfilePage from './features/auth/ProfilePage'
import { ForgotPasswordPage, ResetPasswordPage } from './features/auth/PasswordResetPages'
import BookmarksPage from './features/orgs/BookmarksPage'
import { PrivacyPage, TermsPage } from './features/auth/LegalPages'
import BrowseItemDetailPage from './features/catalog/BrowseItemDetailPage'
import ProvidersPage from './features/catalog/ProvidersPage'
import ProviderDetailPage from './features/catalog/ProviderDetailPage'
import ItemTypeManagementPage from './features/catalog/ItemTypeManagementPage'
import MyReservationsPage from './features/reservations/MyReservationsPage'
import BorrowerReservationDetailPage from './features/reservations/BorrowerReservationDetailPage'
import OrgsPage from './features/orgs/OrgsPage'
import AdminPage from './features/orgs/AdminPage'
import LendingPolicyPage from './features/orgs/LendingPolicyPage'
import OperatorPage from './features/loans/OperatorPage'
import HistoryPage from './features/loans/HistoryPage'
import OperatorReservationPage from './features/loans/OperatorReservationPage'
import ReturnRequestPage from './features/loans/ReturnRequestPage'
import NotificationsPage from './features/notifications/NotificationsPage'

/**
 * All routes in one place. Add yours under the AppLayout children (logged-in pages) or next
 * to /login (public pages: signup, password reset, terms, privacy - DOC-04).
 */
export const router = createBrowserRouter([
  { path: '/login', element: <LoginPage /> },
  { path: '/signup', element: <SignupPage /> },
  { path: '/terms', element: <TermsPage /> },
  { path: '/privacy', element: <PrivacyPage /> },
  { path: '/forgot-password', element: <ForgotPasswordPage /> },
  { path: '/reset-password', element: <ResetPasswordPage /> },
  {
    element: <AppLayout />,
    children: [
      { index: true, element: <Navigate to="/providers" replace /> },
      { path: 'providers', element: <ProvidersPage /> },
      { path: 'providers/:providerId', element: <ProviderDetailPage /> },
      { path: 'providers/:providerId/items/:itemId', element: <BrowseItemDetailPage /> },
      { path: 'catalog/manage', element: <ItemTypeManagementPage /> },
      { path: 'provider/policy', element: <LendingPolicyPage /> },
      { path: 'reservations', element: <MyReservationsPage /> },
      { path: 'reservations/:reservationId/return', element: <ReturnRequestPage /> },
      { path: 'history', element: <HistoryPage /> },
      { path: 'reservations/:reservationRef', element: <BorrowerReservationDetailPage /> },
      { path: 'orgs', element: <OrgsPage /> },
      { path: 'admin', element: <AdminPage /> },
      { path: 'operator', element: <OperatorPage /> },
      { path: 'operator/:providerId/history', element: <HistoryPage /> },
      {
        path: 'operator/:providerId/reservations/:reservationId',
        element: <OperatorReservationPage />,
      },
      { path: 'notifications', element: <NotificationsPage /> },
      { path: 'profile', element: <ProfilePage /> },
      { path: 'bookmarks', element: <BookmarksPage /> },
    ],
  },
])
