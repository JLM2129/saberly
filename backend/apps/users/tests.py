from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

User = get_user_model()


class UserProfileOwnershipTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='profile-owner@test.com',
            password='password123',
            full_name='Ana Perfil',
        )
        self.other = User.objects.create_user(
            email='profile-other@test.com',
            password='password123',
            full_name='Otro Perfil',
        )
        self.client.force_authenticate(user=self.user)

    def test_profile_returns_only_authenticated_user_data(self):
        response = self.client.get('/api/users/profile/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['email'], 'profile-owner@test.com')
        self.assertEqual(response.data['id'], self.user.id)
        body = response.content.decode()
        self.assertNotIn('profile-other@test.com', body)
        self.assertNotIn('Otro Perfil', body)

    def test_profile_patch_cannot_escalate_roles(self):
        response = self.client.patch(
            '/api/users/profile/',
            {'is_teacher': True, 'is_content_admin': True, 'is_verified': True},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_teacher)
        self.assertFalse(self.user.is_content_admin)
        self.assertFalse(response.data['is_teacher'])
        self.assertFalse(response.data['is_content_admin'])
