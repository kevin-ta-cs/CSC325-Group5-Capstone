from io import BytesIO
import json
import os
import tempfile
from datetime import date, datetime, time, timezone
from types import SimpleNamespace
from unittest.mock import patch

import httpx2
from PIL import Image
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.staticfiles import finders
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.template.loader import render_to_string
from django.urls import reverse
from google import genai
from google.genai import errors as genai_errors
from google.genai.models import Models

from .forms import FoundItemForm
from .matching import MatchingError, find_possible_matches
from .models import FoundItem, FoundItemInquiry
from .pages import REPORTS
from .photo_analysis import (
	ALLOWED_CATEGORIES,
	MAX_IMAGE_SIZE,
	PhotoAnalysisError,
	analyze_item_photo,
)

User = get_user_model()
GeminiClient = genai.Client


class StaffAdministrationTests(SimpleTestCase):
	def test_admin_template_loads_findit_custom_assets(self):
		rendered = render_to_string(
			'admin/base_site.html',
			{'title': 'Site administration'},
		)

		self.assertIn('/static/myapp/admin.css', rendered)
		self.assertIn('/static/myapp/admin-theme.js', rendered)
		self.assertIn('/static/myapp/admin-actions.js', rendered)

	def test_admin_custom_styles_and_scripts_are_discoverable(self):
		self.assertIsNotNone(finders.find('myapp/admin.css'))
		self.assertIsNotNone(finders.find('myapp/admin-theme.js'))
		self.assertIsNotNone(finders.find('myapp/admin-actions.js'))


class PhotoAnalysisTests(SimpleTestCase):
	def create_image(self, *, name='item.png', content_type='image/png'):
		image_data = BytesIO()
		Image.new('RGB', (2, 2), color='blue').save(image_data, format='PNG')
		return SimpleUploadedFile(name, image_data.getvalue(), content_type=content_type)

	def mock_response(self, gemini_client, payload):
		gemini_client.return_value.__enter__.return_value = (
			gemini_client.return_value
		)
		gemini_client.return_value.models.generate_content.return_value = (
			SimpleNamespace(text=json.dumps(payload))
		)

	def test_analyze_photo_returns_structured_visible_item_details(self):
		expected = {
			'item_count': 1,
			'items': [{
				'item_name': 'Blue backpack',
				'category': 'Bags & Luggage',
				'color': 'Blue',
				'description': 'A blue backpack with two visible front pockets.',
			}],
		}
		image = self.create_image()
		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': 'unit-test-key'}),
			patch('myapp.photo_analysis.genai.Client') as gemini_client,
		):
			self.mock_response(gemini_client, expected)
			result = analyze_item_photo(image)

		self.assertEqual(result, expected)
		gemini_client.assert_called_once_with(api_key='unit-test-key')
		request = gemini_client.return_value.models.generate_content.call_args
		self.assertEqual(request.kwargs['model'], 'gemini-3.5-flash-lite')
		self.assertEqual(
			request.kwargs['config'].response_schema['properties']['items']['items']
			['properties']['category']['enum'],
			list(ALLOWED_CATEGORIES),
		)
		prompt = request.kwargs['contents'][0]
		self.assertIn('each distinct item', prompt)
		self.assertIn('Ignore background objects, furniture, hands, people', prompt)
		self.assertIn('Never combine multiple items into one description', prompt)
		self.assertIn('empty array and item_count 0', prompt)
		self.assertIn('an item-only description', prompt)
		self.assertIn('clearly visible brand or logo', prompt)
		self.assertIn('one concise sentence of about 10-20 words', prompt)
		self.assertIn('Do not invent details that are not clearly visible', prompt)
		image_part = request.kwargs['contents'][1]
		self.assertEqual(image_part.inline_data.mime_type, 'image/png')
		image.seek(0)
		self.assertEqual(image_part.inline_data.data, image.read())

	def test_analyze_photo_returns_zero_items_when_no_reportable_item_is_clear(self):
		expected = {'item_count': 0, 'items': []}
		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': 'unit-test-key'}),
			patch('myapp.photo_analysis.genai.Client') as gemini_client,
		):
			self.mock_response(gemini_client, expected)
			result = analyze_item_photo(self.create_image())

		self.assertEqual(result, expected)

	def test_analyze_photo_returns_multiple_items_separately(self):
		expected = {
			'item_count': 2,
			'items': [
				{
					'item_name': 'Blue water bottle',
					'category': 'Accessories',
					'color': 'Blue',
					'description': 'A blue reusable bottle with a black cap.',
				},
				{
					'item_name': 'Silver key ring',
					'category': 'Keys',
					'color': 'Silver',
					'description': 'A silver key ring holding three visible keys.',
				},
			],
		}
		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': 'unit-test-key'}),
			patch('myapp.photo_analysis.genai.Client') as gemini_client,
		):
			self.mock_response(gemini_client, expected)
			result = analyze_item_photo(self.create_image())

		self.assertEqual(result, expected)
		self.assertEqual(result['item_count'], len(result['items']))
		self.assertNotEqual(
			result['items'][0]['description'],
			result['items'][1]['description'],
		)

	def test_invalid_image_type_is_rejected_without_calling_gemini(self):
		invalid_image = SimpleUploadedFile(
			'item.txt',
			b'not an image',
			content_type='text/plain',
		)
		with patch('myapp.photo_analysis.genai.Client') as gemini_client:
			with self.assertRaisesMessage(
				PhotoAnalysisError,
				'Unsupported image type. Choose a JPEG, PNG, or WebP image.',
			):
				analyze_item_photo(invalid_image)

		gemini_client.assert_not_called()

	def test_image_larger_than_limit_is_rejected_without_calling_gemini(self):
		large_image = SimpleUploadedFile(
			'large.png',
			b'x' * (MAX_IMAGE_SIZE + 1),
			content_type='image/png',
		)
		with patch('myapp.photo_analysis.genai.Client') as gemini_client:
			with self.assertRaisesMessage(
				PhotoAnalysisError,
				'This image is too large. Choose an image that is 5 MB or smaller.',
			):
				analyze_item_photo(large_image)

		gemini_client.assert_not_called()

	def test_corrupted_image_is_rejected_with_friendly_message(self):
		corrupted_image = SimpleUploadedFile(
			'item.png',
			b'not actually an image',
			content_type='image/png',
		)
		with patch('myapp.photo_analysis.genai.Client') as gemini_client:
			with self.assertRaisesMessage(
				PhotoAnalysisError,
				"We couldn't read this image. Try a valid JPEG, PNG, or WebP file.",
			):
				analyze_item_photo(corrupted_image)

		gemini_client.assert_not_called()

	def test_invalid_category_from_gemini_is_rejected(self):
		response = {
			'item_count': 1,
			'items': [{
				'item_name': 'Blue backpack',
				'category': 'Personal Property',
				'color': 'Blue',
				'description': 'A blue backpack.',
			}],
		}
		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': 'unit-test-key'}),
			patch('myapp.photo_analysis.genai.Client') as gemini_client,
		):
			self.mock_response(gemini_client, response)
			with self.assertRaises(PhotoAnalysisError):
				analyze_item_photo(self.create_image())

	def test_item_count_must_match_items_length(self):
		response = {
			'item_count': 2,
			'items': [{
				'item_name': 'Blue backpack',
				'category': 'Bags & Luggage',
				'color': 'Blue',
				'description': 'A blue backpack.',
			}],
		}
		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': 'unit-test-key'}),
			patch('myapp.photo_analysis.genai.Client') as gemini_client,
		):
			self.mock_response(gemini_client, response)
			with self.assertRaisesMessage(
				PhotoAnalysisError,
				'AI photo analysis returned an invalid response.',
			):
				analyze_item_photo(self.create_image())

	def test_malformed_item_in_gemini_response_is_rejected(self):
		response = {
			'item_count': 1,
			'items': [{
				'item_name': 'Blue backpack',
				'category': 'Bags & Luggage',
				'color': 'Blue',
			}],
		}
		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': 'unit-test-key'}),
			patch('myapp.photo_analysis.genai.Client') as gemini_client,
		):
			self.mock_response(gemini_client, response)
			with self.assertRaisesMessage(
				PhotoAnalysisError,
				'AI photo analysis returned an invalid response.',
			):
				analyze_item_photo(self.create_image())

	def test_malformed_gemini_json_is_rejected(self):
		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': 'unit-test-key'}),
			patch('myapp.photo_analysis.genai.Client') as gemini_client,
		):
			gemini_client.return_value.__enter__.return_value = (
				gemini_client.return_value
			)
			gemini_client.return_value.models.generate_content.return_value = (
				SimpleNamespace(text='not JSON')
			)
			with self.assertRaisesMessage(
				PhotoAnalysisError,
				'AI photo analysis returned an invalid response.',
			):
				analyze_item_photo(self.create_image())

	def test_missing_api_key_is_reported_without_calling_gemini(self):
		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': ''}),
			patch('myapp.photo_analysis.genai.Client') as gemini_client,
		):
			with self.assertRaisesMessage(
				PhotoAnalysisError,
				'AI photo analysis is not configured.',
			):
				analyze_item_photo(self.create_image())

		gemini_client.assert_not_called()

	def test_gemini_api_error_becomes_friendly_photo_analysis_error(self):
		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': 'unit-test-key'}),
			patch('myapp.photo_analysis.genai.Client') as gemini_client,
		):
			gemini_client.return_value.__enter__.return_value = (
				gemini_client.return_value
			)
			gemini_client.return_value.models.generate_content.side_effect = (
				genai_errors.APIError(503, {'error': 'service unavailable'})
			)
			with self.assertRaisesMessage(
				PhotoAnalysisError,
				'Photo analysis is temporarily unavailable. Please try again.',
			):
				analyze_item_photo(self.create_image())

	def test_gemini_timeout_becomes_friendly_timeout_error(self):
		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': 'unit-test-key'}),
			patch('myapp.photo_analysis.genai.Client') as gemini_client,
		):
			gemini_client.return_value.__enter__.return_value = gemini_client.return_value
			gemini_client.return_value.models.generate_content.side_effect = (
				httpx2.TimeoutException('private timeout details')
			)
			with self.assertRaisesMessage(
				PhotoAnalysisError,
				'Photo analysis is taking too long. Please try again.',
			) as raised:
				analyze_item_photo(self.create_image())

		self.assertNotIn('private timeout details', str(raised.exception))

	def test_gemini_gateway_timeout_becomes_friendly_timeout_error(self):
		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': 'unit-test-key'}),
			patch('myapp.photo_analysis.genai.Client') as gemini_client,
		):
			gemini_client.return_value.__enter__.return_value = gemini_client.return_value
			gemini_client.return_value.models.generate_content.side_effect = (
				genai_errors.APIError(504, {'error': 'private timeout details'})
			)
			with self.assertRaisesMessage(
				PhotoAnalysisError,
				'Photo analysis is taking too long. Please try again.',
			):
				analyze_item_photo(self.create_image())

	def test_gemini_network_error_becomes_friendly_unavailable_error(self):
		request = httpx2.Request('POST', 'https://example.test')
		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': 'unit-test-key'}),
			patch('myapp.photo_analysis.genai.Client') as gemini_client,
		):
			gemini_client.return_value.__enter__.return_value = gemini_client.return_value
			gemini_client.return_value.models.generate_content.side_effect = (
				httpx2.ConnectError('private network detail', request=request)
			)
			with self.assertRaisesMessage(
				PhotoAnalysisError,
				'Photo analysis is temporarily unavailable. Please try again.',
			) as raised:
				analyze_item_photo(self.create_image())

		self.assertNotIn('private network detail', str(raised.exception))

	def test_unexpected_gemini_exception_is_not_exposed(self):
		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': 'unit-test-key'}),
			patch('myapp.photo_analysis.genai.Client') as gemini_client,
		):
			gemini_client.return_value.__enter__.return_value = gemini_client.return_value
			gemini_client.return_value.models.generate_content.side_effect = (
				RuntimeError('private server detail')
			)
			with self.assertRaisesMessage(
				PhotoAnalysisError,
				'Photo analysis is temporarily unavailable. Please try again.',
			) as raised:
				analyze_item_photo(self.create_image())

		self.assertNotIn('private server detail', str(raised.exception))

	def test_gemini_client_stays_open_during_image_analysis_and_closes_afterward(self):
		client_transports = []

		def create_client(**kwargs):
			client = GeminiClient(**kwargs)
			client_transports.append(client._api_client._httpx_client)
			return client

		def generate_content(models, **kwargs):
			if models._api_client._httpx_client.is_closed:
				raise RuntimeError(
					"Cannot send a request, as the client has been closed."
				)
			return SimpleNamespace(
				text=json.dumps({
					'item_count': 1,
					'items': [{
						'item_name': 'Blue backpack',
						'category': 'Bags & Luggage',
						'color': 'Blue',
						'description': 'A blue backpack.',
					}],
				})
			)

		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': 'unit-test-key'}),
			patch('myapp.photo_analysis.genai.Client', side_effect=create_client),
			patch.object(Models, 'generate_content', new=generate_content),
		):
			result = analyze_item_photo(self.create_image())

		self.assertEqual(result['items'][0]['item_name'], 'Blue backpack')
		self.assertEqual(len(client_transports), 1)
		self.assertTrue(client_transports[0].is_closed)


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class PhotoAnalysisEndpointTests(TestCase):
	password = 'CampusFind!2026Strong'

	def create_user(self):
		return User.objects.create_user(
			username='photo-endpoint-user',
			email='photo-endpoint-user@example.com',
			password=self.password,
		)

	def create_image(self):
		image_data = BytesIO()
		Image.new('RGB', (2, 2), color='blue').save(image_data, format='PNG')
		return SimpleUploadedFile(
			'item.png',
			image_data.getvalue(),
			content_type='image/png',
		)

	def test_photo_analysis_endpoint_requires_login(self):
		response = self.client.post(
			reverse('analyze_uploaded_item_photo'),
			{'image': self.create_image()},
		)

		self.assertRedirects(
			response,
			f'{reverse("login")}?next={reverse("analyze_uploaded_item_photo")}',
		)
		self.assertFalse(FoundItem.objects.exists())

	def test_photo_analysis_endpoint_returns_structured_json_without_saving(self):
		self.client.force_login(self.create_user())
		analysis = {
			'item_count': 1,
			'items': [{
				'item_name': 'Blue backpack',
				'category': 'Bags & Luggage',
				'color': 'Blue',
				'description': 'A blue backpack with two front pockets.',
			}],
		}

		with patch(
			'myapp.views.analyze_item_photo',
			return_value=analysis,
		) as analyze_photo:
			response = self.client.post(
				reverse('analyze_uploaded_item_photo'),
				{'image': self.create_image()},
			)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json(), analysis)
		analyze_photo.assert_called_once()
		self.assertEqual(
			analyze_photo.call_args.args[0].name,
			'item.png',
		)
		self.assertFalse(FoundItem.objects.exists())

	def test_photo_analysis_endpoint_returns_zero_and_multiple_item_shapes(self):
		self.client.force_login(self.create_user())
		analyses = [
			{'item_count': 0, 'items': []},
			{
				'item_count': 2,
				'items': [
					{
						'item_name': 'Blue water bottle',
						'category': 'Accessories',
						'color': 'Blue',
						'description': 'A blue reusable bottle.',
					},
					{
						'item_name': 'Silver key ring',
						'category': 'Keys',
						'color': 'Silver',
						'description': 'A silver key ring with three keys.',
					},
				],
			},
		]

		for analysis in analyses:
			with self.subTest(item_count=analysis['item_count']):
				with patch(
					'myapp.views.analyze_item_photo',
					return_value=analysis,
				):
					response = self.client.post(
						reverse('analyze_uploaded_item_photo'),
						{'image': self.create_image()},
					)

				self.assertEqual(response.status_code, 200)
				self.assertEqual(response.json(), analysis)
				self.assertFalse(FoundItem.objects.exists())

	def test_photo_analysis_endpoint_reports_missing_image_as_json(self):
		self.client.force_login(self.create_user())

		with patch('myapp.views.analyze_item_photo') as analyze_photo:
			response = self.client.post(
				reverse('analyze_uploaded_item_photo'),
				{},
			)

		self.assertEqual(response.status_code, 400)
		self.assertEqual(
			response.json(),
			{'error': 'An image upload is required.'},
		)
		analyze_photo.assert_not_called()
		self.assertFalse(FoundItem.objects.exists())

	def test_photo_analysis_endpoint_reports_invalid_image_as_json(self):
		self.client.force_login(self.create_user())

		with patch(
			'myapp.views.analyze_item_photo',
			side_effect=PhotoAnalysisError(
				"We couldn't read this image. Try a valid JPEG, PNG, or WebP file."
			),
		):
			response = self.client.post(
				reverse('analyze_uploaded_item_photo'),
				{'image': self.create_image()},
			)

		self.assertEqual(response.status_code, 400)
		self.assertEqual(
			response.json(),
			{
				'error': (
					"We couldn't read this image. "
					"Try a valid JPEG, PNG, or WebP file."
				)
			},
		)
		self.assertFalse(FoundItem.objects.exists())

	def test_photo_analysis_endpoint_reports_gemini_failure_without_details(self):
		self.client.force_login(self.create_user())

		with patch(
			'myapp.views.analyze_item_photo',
			side_effect=PhotoAnalysisError(
				'Photo analysis is temporarily unavailable. Please try again.'
			),
		):
			response = self.client.post(
				reverse('analyze_uploaded_item_photo'),
				{'image': self.create_image()},
			)

		self.assertEqual(response.status_code, 503)
		self.assertEqual(
			response.json(),
			{
				'error': (
					'Photo analysis is temporarily unavailable. Please try again.'
				)
			},
		)
		self.assertFalse(FoundItem.objects.exists())

	def test_photo_analysis_endpoint_returns_gateway_timeout_without_details(self):
		self.client.force_login(self.create_user())

		with patch(
			'myapp.views.analyze_item_photo',
			side_effect=PhotoAnalysisError(
				'Photo analysis is taking too long. Please try again.'
			),
		):
			response = self.client.post(
				reverse('analyze_uploaded_item_photo'),
				{'image': self.create_image()},
			)

		self.assertEqual(response.status_code, 504)
		self.assertEqual(
			response.json(),
			{'error': 'Photo analysis is taking too long. Please try again.'},
		)
		self.assertFalse(FoundItem.objects.exists())

	def test_photo_analysis_endpoint_hides_unexpected_exception_details(self):
		self.client.force_login(self.create_user())

		with patch(
			'myapp.views.analyze_item_photo',
			side_effect=RuntimeError('private server detail'),
		):
			response = self.client.post(
				reverse('analyze_uploaded_item_photo'),
				{'image': self.create_image()},
			)

		self.assertEqual(response.status_code, 503)
		self.assertEqual(
			response.json(),
			{
				'error': (
					'Photo analysis is temporarily unavailable. Please try again.'
				)
			},
		)
		self.assertNotIn('private server detail', response.content.decode())
		self.assertFalse(FoundItem.objects.exists())
	def test_photo_analysis_endpoint_returns_json_405_for_other_methods(self):
		self.client.force_login(self.create_user())

		response = self.client.get(reverse('analyze_uploaded_item_photo'))

		self.assertEqual(response.status_code, 405)
		self.assertEqual(response['Allow'], 'POST')
		self.assertEqual(
			response.json(),
			{'error': 'Only POST requests are supported.'},
		)
		self.assertFalse(FoundItem.objects.exists())

	def test_photo_analysis_endpoint_enforces_csrf(self):
		client = Client(enforce_csrf_checks=True)
		client.force_login(self.create_user())
		form_response = client.get(reverse('found_report'), {'type': 'lost'})
		csrf_token = form_response.cookies['csrftoken'].value

		with patch(
			'myapp.views.analyze_item_photo',
			return_value={
				'item_count': 1,
				'items': [{
					'item_name': 'Blue backpack',
					'category': 'Bags & Luggage',
					'color': 'Blue',
					'description': 'A blue backpack.',
				}],
			},
		) as analyze_photo:
			response = client.post(
				reverse('analyze_uploaded_item_photo'),
				{'image': self.create_image()},
				HTTP_X_CSRFTOKEN=csrf_token,
			)

		self.assertEqual(response.status_code, 200)
		analyze_photo.assert_called_once()
		self.assertFalse(FoundItem.objects.exists())

		response = client.post(
			reverse('analyze_uploaded_item_photo'),
			{'image': self.create_image()},
		)
		self.assertEqual(response.status_code, 403)
		self.assertFalse(FoundItem.objects.exists())


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class GeminiMatchingTests(TestCase):
	password = 'CampusFind!2026Strong'

	def create_user(self):
		return User.objects.create_user(
			username='matching-test-user',
			email='matching-test-user@example.com',
			password=self.password,
		)

	def create_item(self, reporter, *, report_type='found', item_name='Blue bottle'):
		return FoundItem.objects.create(
			reporter=reporter,
			report_type=report_type,
			item_name=item_name,
			description='A bottle with a campus logo.',
			color='Blue',
			category='Accessories',
			location='Campus Center',
			date_found=date(2026, 11, 10),
			time_found=time(14, 35),
		)

	def mock_gemini_response(self, client, payload):
		client.return_value.__enter__.return_value = client.return_value
		client.return_value.models.generate_content.return_value = SimpleNamespace(
			text=json.dumps(payload),
		)

	def test_gemini_client_stays_open_during_request_and_closes_afterward(self):
		reporter = self.create_user()
		self.create_item(reporter)
		client_transports = []

		def create_client(**kwargs):
			client = GeminiClient(**kwargs)
			client_transports.append(client._api_client._httpx_client)
			return client

		def generate_content(models, **kwargs):
			if models._api_client._httpx_client.is_closed:
				raise RuntimeError(
					"Cannot send a request, as the client has been closed."
				)
			return SimpleNamespace(text='{"matches": []}')

		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': 'unit-test-key'}),
			patch('myapp.matching.genai.Client', side_effect=create_client),
			patch.object(Models, 'generate_content', new=generate_content),
		):
			matches = find_possible_matches(item_name='Lost keys')

		self.assertEqual(matches, [])
		self.assertEqual(len(client_transports), 1)
		self.assertTrue(client_transports[0].is_closed)

	def test_matching_returns_only_database_found_items_and_does_not_save_a_report(self):
		reporter = self.create_user()
		found_item = self.create_item(reporter)
		self.create_item(reporter, report_type='lost', item_name='Existing lost item')
		payload = {
			'matches': [
				{
					'item_id': str(found_item.pk),
					'explanation': 'The color and location are consistent.',
				},
				{
					'item_id': '000000000000000000000000',
					'explanation': 'This ID is not in the database.',
				},
			],
		}

		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': 'unit-test-key'}),
			patch('myapp.matching.genai.Client') as gemini_client,
		):
			self.mock_gemini_response(gemini_client, payload)
			matches = find_possible_matches(
				item_name='Blue water bottle',
				description='Lost near the student center.',
				color='Blue',
				location='Campus Center',
			)

		self.assertEqual(
			[(match['item'].pk, match['explanation']) for match in matches],
			[(found_item.pk, 'The color and location are consistent.')],
		)
		self.assertEqual(FoundItem.objects.count(), 2)
		gemini_client.assert_called_once_with(api_key='unit-test-key')
		request = gemini_client.return_value.models.generate_content.call_args
		self.assertEqual(request.kwargs['model'], 'gemini-3.5-flash-lite')
		self.assertIn('Blue water bottle', request.kwargs['contents'])
		self.assertIn(str(found_item.pk), request.kwargs['contents'])
		self.assertNotIn('matching-test-user@example.com', request.kwargs['contents'])
		self.assertNotIn('ownership_question', request.kwargs['contents'])
		self.assertNotIn('specific_area', request.kwargs['contents'])

	def test_explicit_candidates_are_matched_without_database_or_gemini_calls(self):
		candidate = SimpleNamespace(
			pk='evaluation-candidate',
			item_name='Blue reusable water bottle',
			description='Blue bottle with a silver cap.',
			color='Blue',
			location='Campus Center',
		)

		with patch('myapp.matching.genai.Client') as gemini_client:
			matches = find_possible_matches(
				item_name='Blue water bottle',
				description='A reusable blue bottle with a silver lid.',
				color='Blue',
				location='Campus Center',
				candidate_items=[candidate],
			)

		self.assertEqual(matches[0]['item'], candidate)
		self.assertIn('consistent', matches[0]['explanation'])
		gemini_client.assert_not_called()

	def test_explicit_candidates_reject_different_categories_and_colors(self):
		candidate = SimpleNamespace(
			pk='evaluation-candidate',
			item_name='Red baseball cap',
			description='A red cap with a curved brim.',
			color='Red',
			location='Sinclair Hall',
		)

		matches = find_possible_matches(
			item_name='Black calculator',
			description='A scientific calculator.',
			color='Black',
			location='Sinclair Hall',
			candidate_items=[candidate],
		)

		self.assertEqual(matches, [])

	def test_no_found_items_returns_without_calling_gemini(self):
		reporter = self.create_user()
		self.create_item(reporter, report_type='lost', item_name='Only lost item')

		with patch('myapp.matching.genai.Client') as gemini_client:
			matches = find_possible_matches(item_name='Lost keys')

		self.assertEqual(matches, [])
		gemini_client.assert_not_called()

	def test_empty_gemini_matches_returns_empty_list(self):
		reporter = self.create_user()
		self.create_item(reporter)

		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': 'unit-test-key'}),
			patch('myapp.matching.genai.Client') as gemini_client,
		):
			self.mock_gemini_response(gemini_client, {'matches': []})
			matches = find_possible_matches(item_name='Lost keys')

		self.assertEqual(matches, [])

	def test_gemini_api_error_is_reported_as_matching_error(self):
		reporter = self.create_user()
		self.create_item(reporter)

		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': 'unit-test-key'}),
			patch('myapp.matching.genai.Client') as gemini_client,
		):
			gemini_client.return_value.__enter__.return_value = gemini_client.return_value
			gemini_client.return_value.models.generate_content.side_effect = (
				genai_errors.APIError(503, {'error': 'service unavailable'})
			)
			with self.assertRaises(MatchingError) as raised:
				find_possible_matches(item_name='Lost keys')

		self.assertEqual(
			str(raised.exception),
			'AI matching is temporarily unavailable.',
		)
		self.assertEqual(FoundItem.objects.count(), 1)

	def test_missing_api_key_is_reported_without_calling_gemini(self):
		reporter = self.create_user()
		self.create_item(reporter)
		with (
			patch.dict(os.environ, {'GEMINI_API_KEY': ''}),
			patch('myapp.matching.genai.Client') as gemini_client,
		):
			with self.assertRaisesMessage(
				MatchingError,
				'AI matching is not configured.',
			):
				find_possible_matches(item_name='Lost keys')

		gemini_client.assert_not_called()


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class AuthenticationTests(TestCase):
	password = 'CampusFind!2026Strong'

	def create_user(self, username='test-user'):
		return User.objects.create_user(
			username=username,
			email=f'{username}@example.com',
			password=self.password,
		)

	def test_signup_creates_user_with_valid_information(self):
		response = self.client.post(reverse('signup'), {
			'username': 'new-user',
			'email': 'new-user@example.com',
			'password1': self.password,
			'password2': self.password,
		})

		self.assertRedirects(response, reverse('login'))
		user = User.objects.get(username='new-user')
		self.assertEqual(user.email, 'new-user@example.com')
		self.assertTrue(user.check_password(self.password))
		self.assertFalse(user.is_staff)
		self.assertFalse(user.is_superuser)

	def test_signup_page_uses_findit_account_layout(self):
		response = self.client.get(reverse('signup'))

		self.assertContains(response, 'Join FindIt')
		self.assertContains(response, 'Create your member account')
		self.assertContains(response, 'Username')
		self.assertContains(response, 'Campus email')
		self.assertContains(response, 'Confirm password')
		self.assertContains(response, 'name="csrfmiddlewaretoken"')
		self.assertContains(response, 'aria-current="page">Create account</a>')
		self.assertContains(response, 'data-theme-toggle')
		self.assertContains(response, 'localStorage.setItem(storageKey, theme)')
		self.assertContains(
			response,
			f'<a class="header-cta" href="{reverse("found_report")}">Report an item</a>',
			html=True,
		)
		self.assertContains(response, 'body.theme-light .submit-button { background: #003e3a; }')

	def test_signup_rejects_invalid_or_mismatched_passwords(self):
		invalid_submissions = (
			('mismatched-user', self.password, 'Different!2026Password'),
			('weak-password-user', '123', '123'),
		)

		for username, password1, password2 in invalid_submissions:
			with self.subTest(username=username):
				response = self.client.post(reverse('signup'), {
					'username': username,
					'email': f'{username}@example.com',
					'password1': password1,
					'password2': password2,
				})

				self.assertEqual(response.status_code, 200)
				self.assertContains(response, 'errorlist')
				self.assertFalse(User.objects.filter(username=username).exists())

	def test_login_accepts_valid_credentials(self):
		user = self.create_user()

		response = self.client.post(reverse('login'), {
			'username': user.username,
			'password': self.password,
		})

		self.assertRedirects(response, reverse('home'))
		self.assertEqual(self.client.session['_auth_user_id'], str(user.pk))

	def test_login_rejects_invalid_credentials(self):
		user = self.create_user()

		response = self.client.post(reverse('login'), {
			'username': user.username,
			'password': 'incorrect-password',
		})

		self.assertEqual(response.status_code, 200)
		self.assertFalse(response.wsgi_request.user.is_authenticated)
		self.assertNotIn('_auth_user_id', self.client.session)
		self.assertContains(response, 'class="error-summary" role="alert"')
		self.assertContains(response, 'Access your dashboard')

	def test_login_page_has_findit_account_layout_and_csrf(self):
		response = self.client.get(reverse('login'))

		self.assertContains(response, 'Your campus recovery hub')
		self.assertContains(response, 'Access your dashboard')
		self.assertContains(response, 'Campus username')
		self.assertContains(response, 'Log in securely')
		self.assertContains(response, 'name="csrfmiddlewaretoken"')
		self.assertContains(response, 'data-theme-toggle')
		self.assertContains(response, 'localStorage.setItem(storageKey, theme)')
		self.assertContains(response, '--action-green: #003e3a;')
		self.assertContains(
			response,
			f'<a class="header-cta" href="{reverse("found_report")}">Report an item</a>',
			html=True,
		)

	def test_logout_ends_authenticated_session(self):
		user = self.create_user()
		self.client.force_login(user)

		response = self.client.post(reverse('logout'))

		self.assertRedirects(response, reverse('home'))
		self.assertNotIn('_auth_user_id', self.client.session)

	def test_dashboard_requires_login(self):
		response = self.client.get(reverse('user_dashboard'))

		self.assertRedirects(
			response,
			f'{reverse("login")}?next={reverse("user_dashboard")}',
		)

	def test_dashboard_shows_account_information_and_username_form(self):
		user = self.create_user()
		self.client.force_login(user)

		response = self.client.get(reverse('user_dashboard'))

		self.assertContains(response, 'User dashboard')
		self.assertContains(
			response,
			f'<a href="{reverse("user_dashboard")}">Dashboard</a>',
			html=True,
		)
		self.assertNotContains(response, '__DASHBOARD_URL__')
		self.assertContains(response, f'Welcome back, {user.username}.')
		self.assertContains(response, user.username)
		self.assertContains(response, user.email)
		self.assertContains(response, 'Member since')
		self.assertContains(response, 'name="username"')
		self.assertContains(response, 'name="csrfmiddlewaretoken"')
		self.assertContains(response, 'class="dashboard-stats"')
		self.assertContains(response, 'Your reports')
		self.assertContains(response, 'Smart matches')
		self.assertContains(response, 'Claims tracked')
		self.assertContains(response, 'Item status tracking')

	def test_dashboard_explains_ai_photo_descriptions(self):
		user = self.create_user()
		self.client.force_login(user)

		response = self.client.get(reverse('user_dashboard'))

		self.assertContains(response, 'AI photo assistant')
		self.assertContains(response, 'Draft item details from a photo')
		self.assertContains(response, 'Analyze Photo with AI')
		self.assertContains(response, 'item names, categories, colors, and descriptions')
		self.assertNotContains(response, 'Matching features are not available yet')

	def test_dashboard_member_since_uses_account_creation_date(self):
		user = self.create_user()
		user.date_joined = datetime(2020, 5, 17, 23, 45, tzinfo=timezone.utc)
		user.save(update_fields=['date_joined'])
		self.client.force_login(user)

		response = self.client.get(reverse('user_dashboard'))

		self.assertContains(response, '<dd>May 17, 2020</dd>', html=True)

	def test_dashboard_updates_the_authenticated_users_username(self):
		user = self.create_user()
		self.client.force_login(user)

		response = self.client.post(reverse('user_dashboard'), {'username': 'updated-user'})

		self.assertEqual(response.status_code, 302)
		self.assertRedirects(response, reverse('user_dashboard'), fetch_redirect_response=False)
		user.refresh_from_db()
		self.assertEqual(user.username, 'updated-user')
		response = self.client.get(reverse('user_dashboard'))
		self.assertContains(response, 'Your username was updated.')

	def test_dashboard_rejects_an_existing_username(self):
		user = self.create_user()
		self.create_user(username='another-user')
		self.client.force_login(user)

		response = self.client.post(reverse('user_dashboard'), {'username': 'another-user'})

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'A user with that username already exists.')
		user.refresh_from_db()
		self.assertEqual(user.username, 'test-user')

	def test_homepage_displays_authenticated_username(self):
		user = self.create_user()
		self.client.force_login(user)

		response = self.client.get(reverse('home'))

		self.assertContains(
			response,
			f'Welcome, <span class="account-username">{user.username}</span>!',
			html=True,
		)
		self.assertContains(response, 'Log out')
		self.assertContains(response, '<details class="account-menu">', html=False)
		self.assertContains(response, '.account-menu:hover .account-menu-panel,')
		self.assertContains(response, '.account-menu:focus-within .account-menu-panel,')
		self.assertContains(response, '<span class="account-username">test-user</span>', html=True)
		self.assertContains(response, '.account-menu summary:hover .account-username,')
		self.assertContains(response, '.account-menu[open] .account-menu-panel { display: grid; }')
		self.assertContains(
			response,
			f'<a class="header-cta" href="{reverse("found_report")}">Report an item</a>',
			html=True,
		)
		self.assertContains(response, f'<form action="{reverse("logout")}" method="post">', html=False)
		self.assertContains(
			response,
			f'<a class="dashboard-action" href="{reverse("user_dashboard")}">Open your dashboard &nbsp;→</a>',
			html=True,
		)
		self.assertContains(response, f'href="{reverse("user_dashboard")}">Your dashboard</a>')

	def test_homepage_shows_login_and_report_item_links_when_logged_out(self):
		response = self.client.get(reverse('home'))

		self.assertContains(response, f'href="{reverse("login")}"')
		self.assertContains(response, 'Log in')
		self.assertContains(
			response,
			f'<a class="header-cta" href="{reverse("found_report")}">Report an item</a>',
			html=True,
		)
		self.assertNotContains(response, '>Report lost</a>')
		self.assertNotContains(response, '>Report found</a>')
		self.assertContains(response, 'Report an item')
		self.assertContains(response, f'href="{reverse("found_report")}">I found something</a>')
		self.assertContains(
			response,
			f'<a class="dashboard-action" href="{reverse("user_dashboard")}">Open your dashboard &nbsp;→</a>',
			html=True,
		)
		self.assertContains(response, 'data-theme-toggle')

	def test_staff_administration_is_hidden_from_non_staff_users(self):
		response = self.client.get(reverse('home'))
		self.assertNotContains(response, 'href="/admin/"')
		self.assertNotContains(response, 'Staff administration')
		self.assertNotContains(response, 'Central report management')

		member = self.create_user()
		self.client.force_login(member)
		response = self.client.get(reverse('user_dashboard'))
		self.assertNotContains(response, 'href="/admin/"')
		self.assertNotContains(response, 'Staff administration')

	def test_staff_administration_is_visible_to_staff_users(self):
		staff_user = self.create_user(username='staff-user')
		staff_user.is_staff = True
		staff_user.save(update_fields=['is_staff'])
		self.client.force_login(staff_user)

		home_response = self.client.get(reverse('home'))
		self.assertContains(home_response, 'Staff administration')
		self.assertContains(home_response, 'Central report management')

		dashboard_response = self.client.get(reverse('user_dashboard'))
		self.assertContains(dashboard_response, 'Staff administration')

	def test_report_item_navigation_does_not_log_out_authenticated_users(self):
		user = self.create_user()
		self.client.force_login(user)

		home_response = self.client.get(reverse('home'))
		self.assertContains(
			home_response,
			f'<a class="header-cta" href="{reverse("found_report")}">Report an item</a>',
			html=True,
		)

		report_response = self.client.get(reverse('found_report'))
		self.assertContains(report_response, 'Report a found item')
		self.assertEqual(
			self.client.session['_auth_user_id'],
			str(user.pk),
		)

	def test_homepage_light_mode_action_buttons_have_contrast(self):
		response = self.client.get(reverse('home'))

		self.assertContains(response, 'body.theme-light .pill-button {')
		self.assertContains(response, 'border-color: var(--action-green); background: var(--action-green); color: #fff;')
		self.assertContains(response, 'body.theme-light .pill-button.outline {')
		self.assertContains(response, 'border-color: var(--action-green); background: #fff; color: var(--action-green);')
		self.assertContains(
			response,
			'.browse-link { display: flex; width: fit-content; margin: 28px auto 0; color: var(--white); font-weight: 750; text-decoration: none; }',
		)

	def test_homepage_dark_mode_surfaces_are_dark(self):
		response = self.client.get(reverse('home'))

		self.assertContains(response, 'body.theme-dark {')
		self.assertContains(response, '--teal: #0b211f;')
		self.assertContains(response, '--paper: #111918;')
		self.assertContains(response, 'body.theme-dark .step { border-color: #34423f; background: #111918; }')
		self.assertContains(response, 'body.theme-dark .filters { background: #111918; color: #eef5f3; }')
		self.assertContains(response, 'border-color: #34423f; background-color: #192321; color: #eef5f3; color-scheme: dark;')
		self.assertContains(response, 'body.theme-dark .report-card { border-color: #34423f; background: #111918; color: #eef5f3; }')
		self.assertContains(response, 'body.theme-dark .dashboard-card.secondary {')
		self.assertContains(response, 'body.theme-dark .dashboard-card:not(.secondary) { border: 1px solid #34423f; background: #111918; }')

	def test_homepage_dashboard_cards_match_in_light_mode(self):
		response = self.client.get(reverse('home'))

		self.assertContains(response, 'font-weight: 750; text-align: left; cursor: pointer;')
		self.assertContains(response, 'body.theme-light .dashboard-card:not(.secondary) {')
		self.assertContains(response, 'border: 1px solid #cfe7e1; background: #eaf7f4; color: #163d38;')
		self.assertContains(response, 'body.theme-light .dashboard-card:not(.secondary) p { color: #596b67; }')
		self.assertContains(response, 'body.theme-light .dashboard-card:not(.secondary) a,')

	def test_report_filter_dropdowns_have_right_padding(self):
		response = self.client.get(reverse('home'))

		self.assertContains(response, '.filters select {')
		self.assertContains(response, 'appearance: none;')
		self.assertContains(response, 'background-position: calc(100% - 17px) 50%, calc(100% - 13px) 50%;')

	def test_match_card_matches_dashboard_surfaces_in_both_themes(self):
		response = self.client.get(reverse('home'))

		self.assertContains(response, 'background: #111918; color: #eef5f3;')
		self.assertContains(
			response,
			'body.theme-light .match-card {\n      border-color: #cfe7e1; background: #eaf7f4; color: #163d38;',
		)
		self.assertContains(response, 'body.theme-light .match-card p { color: #163d38; }')
		self.assertContains(response, 'body.theme-light .match-card .match-score { color: #596b67; }')

	def test_account_dark_mode_surfaces_are_dark(self):
		response = self.client.get(reverse('login'))

		self.assertContains(response, 'background: #0b211f; --teal: #0b211f;')
		self.assertContains(response, 'body.theme-dark .auth-panel {')
		self.assertContains(response, 'body.theme-dark .form-panel { background: #111918; }')
		self.assertContains(response, 'body.theme-dark .auth-tabs { background: #202b29; }')
		self.assertContains(response, 'body.theme-dark .auth-input {')

	def test_browse_and_item_detail_dark_surfaces_match(self):
		browse_response = self.client.get(reverse('browse_items'))

		self.assertContains(browse_response, '--paper: #111918;')
		self.assertContains(
			browse_response,
			'body.theme-dark .filters { border-color: #34423f; background: #111918; color: #eef5f3; }',
		)
		self.assertContains(
			browse_response,
			'body.theme-dark .filters select { border-color: #34423f; background-color: #192321; color: #eef5f3; color-scheme: dark; }',
		)

		detail_response = self.client.get(
			reverse('found_item_detail', args=('sample-0',)),
		)

		self.assertContains(detail_response, '--paper: #0b211f;')
		self.assertContains(
			detail_response,
			'body.theme-dark .item-facts { background: #111918; }',
		)
		self.assertContains(
			detail_response,
			'body.theme-dark .inquiry-input { border-color: #34423f; background: #192321; color: #eef5f3; color-scheme: dark; }',
		)

	def test_dashboard_dark_boxes_use_the_shared_surface_color(self):
		self.client.force_login(self.create_user())

		response = self.client.get(reverse('user_dashboard'))

		self.assertContains(response, '--card: #111918;')
		self.assertContains(
			response,
			'body.theme-dark .stat-card { border-color: #34423f; background: #111918; color: #eef5f3; }',
		)
		self.assertContains(
			response,
			'body.theme-dark .owned-report,',
		)
		self.assertContains(
			response,
			'body.theme-dark .dashboard-feature { border: 1px solid #34423f; background: #111918; color: #eef5f3; }',
		)


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class FoundItemReportTests(TestCase):
	password = 'CampusFind!2026Strong'

	def setUp(self):
		self.media_dir = tempfile.TemporaryDirectory()
		self.addCleanup(self.media_dir.cleanup)
		self.media_settings = override_settings(MEDIA_ROOT=self.media_dir.name)
		self.media_settings.enable()
		self.addCleanup(self.media_settings.disable)

	def create_user(self):
		return User.objects.create_user(
			username='found-item-reporter',
			email='found-item-reporter@example.com',
			password=self.password,
		)

	def create_found_item(self, reporter, item_name):
		return FoundItem.objects.create(
			reporter=reporter,
			item_name=item_name,
			description='A reported campus item.',
			category='Accessories',
			location='Campus Center',
			date_found=date(2026, 11, 10),
			time_found=time(14, 35),
		)

	def test_report_form_accepts_optional_color(self):
		form_data = {
			'report_type': 'lost',
			'item_name': 'Blue backpack',
			'category': 'Bags & Luggage',
			'location': 'Campus Center',
			'date_found': '2026-11-10',
		}

		without_color = FoundItemForm(form_data)
		self.assertTrue(without_color.is_valid(), without_color.errors)
		self.assertEqual(without_color.cleaned_data['color'], '')

		with_color = FoundItemForm({**form_data, 'color': 'Blue'})
		self.assertTrue(with_color.is_valid(), with_color.errors)
		self.assertEqual(with_color.cleaned_data['color'], 'Blue')

	def create_uploaded_image(self, name='found-item.png'):
		image_data = BytesIO()
		Image.new('RGB', (1, 1), color='teal').save(image_data, format='PNG')
		return SimpleUploadedFile(
			name,
			image_data.getvalue(),
			content_type='image/png',
		)

	def grant_item_admin_permissions(self, user, *codenames):
		permissions = Permission.objects.filter(
			content_type__app_label='myapp',
			codename__in=codenames,
		)
		user.user_permissions.add(*permissions)

	def test_found_item_report_requires_login(self):
		response = self.client.get(reverse('found_report'))

		self.assertRedirects(
			response,
			f'{reverse("login")}?next={reverse("found_report")}',
		)

	def test_found_item_form_has_required_location_date_time_and_existing_categories(self):
		self.client.force_login(self.create_user())

		response = self.client.get(reverse('found_report'))

		self.assertContains(response, 'Report a found item')
		self.assertContains(response, 'class="report-layout"')
		self.assertContains(response, 'The right details create better matches.')
		self.assertContains(response, 'class="primary-nav"')
		self.assertContains(response, '--teal: #0b211f;')
		self.assertContains(response, 'body.theme-dark .report-card { border-color: #34423f; }')
		self.assertContains(
			response,
			'body.theme-dark .report-input { border-color: #34423f; background: #192321; color: #eef5f3; color-scheme: dark; }',
		)
		self.assertContains(
			response,
			f'<a class="header-cta" href="{reverse("found_report")}">Report an item</a>',
			html=True,
		)
		self.assertNotContains(response, '__FOUND_REPORT_URL__')
		self.assertContains(response, '<select name="location"', html=False)
		self.assertContains(response, 'name="date_found"')
		self.assertContains(response, 'type="date"')
		self.assertContains(response, 'name="time_found"')
		self.assertContains(response, 'type="time"')
		self.assertContains(response, 'enctype="multipart/form-data"')
		self.assertContains(response, 'name="image"')
		self.assertContains(
			response,
			'<button class="photo-analysis-button" type="button" data-photo-analysis-url="/report/photo-analysis/">Analyze Photo with AI</button>',
			html=True,
		)
		self.assertContains(response, 'data-photo-analysis-preview')
		self.assertLess(
			response.content.index(b'class="photo-analysis-section"'),
			response.content.index(b'name="item_name"'),
		)
		self.assertEqual(response.content.count(b'name="image"'), 1)
		self.assertContains(response, 'new FormData()')
		self.assertContains(response, 'formData.append("image",image)')
		self.assertContains(response, '"X-CSRFToken":csrf?.value||""')
		self.assertContains(response, 'photoButton.disabled=true')
		self.assertContains(response, 'Analyzing photo...')
		self.assertContains(response, 'Array.isArray(data.items)')
		self.assertContains(response, 'data.item_count!==data.items.length')
		self.assertContains(
			response,
			'No clear items were detected. Upload a clearer photo or enter the report manually.',
		)
		self.assertContains(response, 'data.items.forEach((item,index)=>')
		self.assertContains(response, '`${data.items.length} items detected`')
		self.assertContains(response, '[["Item name",item.item_name]')
		self.assertContains(response, '["Category",item.category]')
		self.assertContains(response, '["Color",item.color]')
		self.assertContains(response, '["Description",item.description]')
		self.assertContains(response, 'term.textContent=label')
		self.assertContains(
			response,
			'detail.textContent=typeof value==="string"&&value.trim()?value:"Not identified"',
		)
		self.assertNotContains(response, 'innerHTML')
		self.assertContains(response, 'photoButton.disabled=false')
		self.assertContains(response, 'New images stay private until an admin approves them.')
		self.assertContains(response, 'data-report-only="lost"')
		self.assertContains(response, 'data-match-url="/report/lost/matches/"')
		self.assertContains(response, '>Publish found item report</button>', html=False)
		self.assertContains(response, 'I Lost Something')
		self.assertContains(response, 'I Found Something')
		self.assertContains(
			response,
			'<button class="report-toggle-option active" type="button" data-report-type="found" aria-pressed="true">I Found Something</button>',
			html=True,
		)
		self.assertContains(response, 'name="specific_area"')
		self.assertContains(response, 'name="ownership_question"')
		self.assertContains(response, 'data-report-type="lost"')
		self.assertContains(response, 'selectType(typeInput.value)')
		for category in ('Accessories', 'Bags &amp; Luggage', 'Electronics', 'Keys'):
			with self.subTest(category=category):
				self.assertContains(response, category)
		for building in (
			'Amphitheater',
			'Aviation Center',
			'Broad Hollow Bioscience Park One',
			'Broad Hollow Bioscience Park Two',
			'Campus Center',
			'Campus Commons',
			'Conference Center',
			'Gleeson Hall',
			'Greenley Library',
			'Hale Hall',
			'Hooper Hall',
			'Horton Hall',
			'Knapp Hall',
			'Laffin Hall',
			'Lupton Hall',
			'Memorial Hall',
			'Nold Athletic Complex',
			'Quintyne Hall',
			'Roosevelt Hall',
			'School of Business',
			'Sinclair Hall',
			'Thompson Hall',
			'Ward Hall',
			'Whitman Hall',
		):
			with self.subTest(building=building):
				self.assertContains(response, building)

	def test_found_item_report_rejects_missing_required_details(self):
		self.client.force_login(self.create_user())

		response = self.client.post(reverse('found_report'), {'item_name': 'Umbrella'})

		self.assertEqual(response.status_code, 200)
		for field_name in ('category', 'location', 'date_found', 'time_found'):
			with self.subTest(field=field_name):
				self.assertContains(response, f'id="{field_name}-errors"')
		self.assertFalse(FoundItem.objects.exists())

	def test_found_item_report_rejects_categories_outside_the_dropdown(self):
		self.client.force_login(self.create_user())

		response = self.client.post(reverse('found_report'), {
			'item_name': 'Umbrella',
			'category': 'Furniture',
			'location': 'Campus Center',
			'date_found': '2026-11-10',
			'time_found': '14:35',
		})

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'Select a valid choice')
		self.assertFalse(FoundItem.objects.exists())

	def test_found_item_report_rejects_buildings_outside_the_dropdown(self):
		self.client.force_login(self.create_user())

		response = self.client.post(reverse('found_report'), {
			'item_name': 'Umbrella',
			'category': 'Accessories',
			'location': 'Off Campus',
			'date_found': '2026-11-10',
			'time_found': '14:35',
		})

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'Select a valid choice')
		self.assertFalse(FoundItem.objects.exists())

	def test_found_item_report_saves_and_appears_in_catalog(self):
		user = self.create_user()
		self.client.force_login(user)

		response = self.client.post(reverse('found_report'), {
			'item_name': 'Blue water bottle',
			'description': 'Found beside the north entrance.',
			'category': 'Accessories',
			'location': 'Campus Center',
			'specific_area': 'By the north entrance',
			'ownership_question': 'What sticker is on the bottle?',
			'date_found': '2026-11-10',
			'time_found': '14:35',
		})

		self.assertRedirects(
			response,
			reverse('found_report'),
			fetch_redirect_response=False,
		)
		item = FoundItem.objects.get()
		self.assertEqual(item.reporter, user)
		self.assertEqual(item.report_type, 'found')
		self.assertEqual(item.category, 'Accessories')
		self.assertEqual(item.location, 'Campus Center')
		self.assertEqual(item.specific_area, 'By the north entrance')
		self.assertEqual(item.ownership_question, 'What sticker is on the bottle?')
		self.assertEqual(item.date_found.isoformat(), '2026-11-10')
		self.assertEqual(item.time_found.strftime('%H:%M'), '14:35')

		response = self.client.get(reverse('found_report'))
		self.assertContains(response, 'Your found item was reported.')
		response = self.client.get(reverse('browse_items'))
		self.assertContains(response, 'Blue water bottle')
		self.assertContains(response, 'Campus Center')
		self.assertContains(response, 'By the north entrance')
		self.assertContains(response, '2:35 PM')
		detail = self.client.get(reverse('found_item_detail', args=(item.pk,)))
		self.assertContains(detail, 'What sticker is on the bottle?')

	def test_report_form_can_toggle_and_submit_a_lost_item_report(self):
		user = self.create_user()
		self.client.force_login(user)

		response = self.client.get(reverse('found_report'), {'type': 'lost'})

		self.assertContains(response, 'data-lost-text="Report a lost item"')
		self.assertContains(response, 'Find Possible Matches')
		self.assertContains(response, 'id="match-results" aria-live="polite"')
		self.assertContains(response, 'new URLSearchParams()')
		self.assertContains(response, 'No possible matches were found.')
		self.assertContains(response, 'name="color"')
		self.assertContains(response, 'values.set("report_type","lost")')
		self.assertContains(
			response,
			'<button class="photo-analysis-button" type="button" data-photo-analysis-url="/report/photo-analysis/">Analyze Photo with AI</button>',
			html=True,
		)
		self.assertLess(
			response.content.index(b'class="photo-analysis-section"'),
			response.content.index(b'name="item_name"'),
		)
		self.assertEqual(response.content.count(b'name="image"'), 1)
		self.assertContains(response, 'Campus building')
		self.assertContains(response, 'Date lost')
		self.assertContains(response, 'Specific area')
		self.assertContains(response, 'data-report-only="found" hidden="hidden"')
		self.assertContains(response, '>Publish lost item report</button>', html=False)
		self.assertContains(
			response,
			'<button class="report-toggle-option active" type="button" data-report-type="lost" aria-pressed="true">I Lost Something</button>',
			html=True,
		)
		self.assertContains(response, 'name="report_type" value="lost"')

	def test_photo_analysis_preview_supports_zero_one_multiple_items_for_both_report_types(self):
		user = self.create_user()
		self.client.force_login(user)

		for report_type in ('found', 'lost'):
			with self.subTest(report_type=report_type):
				response = self.client.get(
					reverse('found_report'),
					{'type': report_type},
				)

				self.assertContains(response, 'Array.isArray(data.items)')
				self.assertContains(response, 'data.items.length===0')
				self.assertContains(
					response,
					'No clear items were detected. Upload a clearer photo or enter the report manually.',
				)
				self.assertContains(response, 'data.items.length===1')
				self.assertContains(response, '`${data.items.length} items detected`')
				self.assertContains(response, 'data.items.forEach((item,index)=>')
				self.assertContains(response, '["Item name",item.item_name]')
				self.assertContains(response, '["Category",item.category]')
				self.assertContains(response, '["Color",item.color]')
				self.assertContains(response, '["Description",item.description]')
				self.assertContains(response, 'data-image-preview hidden')
				self.assertContains(response, 'data-image-preview-image')
				self.assertContains(response, 'Preview of selected item photo')
				self.assertContains(response, 'URL.createObjectURL(image)')
				self.assertContains(response, 'URL.revokeObjectURL(activeImagePreviewUrl)')
				self.assertContains(response, 'imageInput.addEventListener("change"')
				self.assertContains(response, 'imagePreviewElement.removeAttribute("src")')
				self.assertContains(response, 'No image selected.')
				self.assertContains(response, 'This image can’t be previewed.')
				self.assertContains(response, 'max-height: 240px')
				self.assertContains(response, 'object-fit: contain')
				self.assertContains(response, 'photoAnalysisRequest+=1')
				self.assertLess(
					response.content.index(b'name="image"'),
					response.content.index(b'data-image-preview hidden'),
				)
				self.assertLess(
					response.content.index(b'data-image-preview hidden'),
					response.content.index(b'class="photo-analysis-button"'),
				)
				self.assertContains(response, 'itemSection.className="photo-analysis-item"')
				self.assertContains(response, 'selectButton.type="button"')
				self.assertContains(response, 'selectButton.textContent="Select This Item"')
				self.assertContains(response, 'selectButton.textContent="Selected"')
				self.assertContains(response, 'selectedItemSection.classList.remove("selected")')
				self.assertContains(response, 'itemSection.classList.add("selected")')
				self.assertContains(response, '.photo-analysis-item.selected')
				self.assertContains(response, 'item_name:item.item_name,color:item.color,description:item.description')
				self.assertContains(response, 'form.querySelector("[name=category]")')
				self.assertContains(response, 'option.value===item.category')
				self.assertContains(response, 'window.confirm(')
				self.assertContains(response, 'field.value!==value')
				self.assertContains(response, 'lastAppliedValues[name]!==field.value')
				self.assertContains(response, 'field.value=value')
				self.assertContains(response, 'lastAppliedValues=null')
				self.assertNotContains(response, 'form.submit()')
				self.assertContains(response, 'photoButton.disabled=true')
				self.assertContains(response, 'photoButton.disabled=false')
				self.assertContains(response, '"X-CSRFToken":csrf?.value||""')
				self.assertContains(response, 'photoPreview.textContent="Analyzing photo..."')
				self.assertContains(response, 'Select a photo first, then try analyzing it.')
				self.assertContains(response, 'typeof data?.error==="string"?data.error')
				self.assertContains(response, 'error instanceof TypeError')
				self.assertContains(response, 'Check your connection and try again.')
				self.assertContains(response, 'finally{if(requestId===photoAnalysisRequest)photoButton.disabled=false;}')
				self.assertContains(response, 'if(requestId!==photoAnalysisRequest)return;')
				self.assertNotContains(response, 'innerHTML')
				self.assertEqual(response.content.count(b'name="image"'), 1)

		response = self.client.post(
			reverse('found_report'),
			{
				'report_type': 'lost',
				'item_name': 'Lost blue backpack',
				'description': 'Last seen near the library.',
				'color': 'Blue',
				'category': 'Bags & Luggage',
				'location': 'Greenley Library',
				'date_found': '2026-11-10',
				'specific_area': 'Near the north entrance',
			},
		)

		self.assertRedirects(
			response,
			reverse('found_report'),
			fetch_redirect_response=False,
		)
		item = FoundItem.objects.get()
		self.assertEqual(item.report_type, 'lost')
		self.assertEqual(item.color, 'Blue')
		self.assertEqual(item.specific_area, 'Near the north entrance')
		self.assertIsNone(item.time_found)

		detail = self.client.get(reverse('found_item_detail', args=(item.pk,)))
		self.assertContains(detail, 'Lost item')
		self.assertContains(detail, '<dt>Building lost</dt>', html=True)
		self.assertContains(detail, '<dt>Date lost</dt>', html=True)
		self.assertContains(detail, '<dt>Specific area</dt>', html=True)
		self.assertNotContains(detail, '<dt>Time lost</dt>', html=False)
		self.assertContains(self.client.get(reverse('browse_items'), {'type': 'lost'}), 'Lost blue backpack')

	def test_match_endpoint_returns_found_item_details_without_saving_lost_report(self):
		user = self.create_user()
		self.client.force_login(user)
		found_item = self.create_found_item(user, 'Blue water bottle')
		image = self.create_uploaded_image()

		with patch('myapp.views.find_possible_matches') as find_matches:
			find_matches.return_value = [{
				'item': found_item,
				'explanation': 'The color and building are similar.',
			}]
			response = self.client.post(
				reverse('find_lost_item_matches'),
				{
					'report_type': 'lost',
					'item_name': 'Lost blue bottle',
					'description': 'A bottle with a campus logo.',
					'color': 'Blue',
					'location': 'Campus Center',
					'image': image,
				},
			)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(
			response.json(),
			{
				'ok': True,
				'matches': [{
					'item_id': str(found_item.pk),
					'item_name': 'Blue water bottle',
					'description': 'A reported campus item.',
					'location': 'Campus Center',
					'explanation': 'The color and building are similar.',
				}],
			},
		)
		self.assertEqual(FoundItem.objects.count(), 1)
		find_matches.assert_called_once_with(
			item_name='Lost blue bottle',
			description='A bottle with a campus logo.',
			color='Blue',
			location='Campus Center',
		)

	def test_match_endpoint_requires_login_and_lost_report_type(self):
		url = reverse('find_lost_item_matches')
		response = self.client.post(url, {'report_type': 'lost', 'item_name': 'Lost keys'})
		self.assertRedirects(response, f'{reverse("login")}?next={url}')

		self.client.force_login(self.create_user())
		with patch('myapp.views.find_possible_matches') as find_matches:
			response = self.client.post(
				url,
				{'report_type': 'found', 'item_name': 'Found keys'},
			)

		self.assertEqual(response.status_code, 400)
		self.assertFalse(response.json()['ok'])
		find_matches.assert_not_called()
		self.assertFalse(FoundItem.objects.exists())

	def test_match_endpoint_returns_empty_matches_without_saving_report(self):
		user = self.create_user()
		self.client.force_login(user)

		with patch('myapp.views.find_possible_matches', return_value=[]) as find_matches:
			response = self.client.post(
				reverse('find_lost_item_matches'),
				{
					'report_type': 'lost',
					'item_name': 'Lost green umbrella',
					'location': 'Campus Center',
				},
			)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json(), {'ok': True, 'matches': []})
		self.assertFalse(FoundItem.objects.exists())
		find_matches.assert_called_once()

	def test_match_endpoint_returns_friendly_error_and_report_can_still_be_submitted(self):
		user = self.create_user()
		self.client.force_login(user)

		with patch(
			'myapp.views.find_possible_matches',
			side_effect=MatchingError('Private API details and key'),
		):
			response = self.client.post(
				reverse('find_lost_item_matches'),
				{
					'report_type': 'lost',
					'item_name': 'Lost green umbrella',
					'location': 'Campus Center',
				},
			)

		self.assertEqual(response.status_code, 503)
		self.assertEqual(
			response.json(),
			{
				'ok': False,
				'error': (
					"We couldn't check for matches right now. "
					'You can still submit your report.'
				),
			},
		)
		self.assertNotIn(b'Private API details', response.content)
		self.assertFalse(FoundItem.objects.exists())

		submit_response = self.client.post(
			reverse('found_report'),
			{
				'report_type': 'lost',
				'item_name': 'Lost green umbrella',
				'category': 'Accessories',
				'location': 'Campus Center',
				'date_found': '2026-11-10',
			},
		)

		self.assertRedirects(
			submit_response,
			reverse('found_report'),
			fetch_redirect_response=False,
		)
		self.assertEqual(FoundItem.objects.count(), 1)
		self.assertEqual(FoundItem.objects.get().report_type, 'lost')

	def test_uploaded_image_is_private_until_an_admin_approves_it(self):
		reporter = self.create_user()
		self.client.force_login(reporter)

		response = self.client.post(
			reverse('found_report'),
			{
				'item_name': 'Blue water bottle',
				'description': 'Found beside the north entrance.',
				'category': 'Accessories',
				'location': 'Campus Center',
				'date_found': '2026-11-10',
				'time_found': '14:35',
				'image': self.create_uploaded_image(),
			},
		)

		self.assertRedirects(
			response,
			reverse('found_report'),
			fetch_redirect_response=False,
		)
		item = FoundItem.objects.get()
		self.assertTrue(item.image)
		self.assertFalse(item.image_approved)

		public_detail = self.client.get(
			reverse('found_item_detail', args=(item.pk,)),
		)
		self.assertNotContains(
			public_detail,
			reverse('found_item_image', args=(item.pk,)),
		)
		self.client.logout()
		self.assertEqual(
			self.client.get(
				reverse('found_item_image', args=(item.pk,)),
			).status_code,
			404,
		)

	def test_report_rejects_non_image_uploads(self):
		self.client.force_login(self.create_user())

		response = self.client.post(
			reverse('found_report'),
			{
				'item_name': 'Blue water bottle',
				'description': 'Found beside the north entrance.',
				'category': 'Accessories',
				'location': 'Campus Center',
				'date_found': '2026-11-10',
				'time_found': '14:35',
				'image': SimpleUploadedFile(
					'not-an-image.txt',
					b'This is not an image.',
					content_type='text/plain',
				),
			},
		)

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'Upload a valid image')
		self.assertFalse(FoundItem.objects.exists())

	def test_only_an_admin_can_approve_and_publish_an_image(self):
		reporter = self.create_user()
		item = self.create_found_item(reporter, 'Blue water bottle')
		item.image.save('found-item.png', self.create_uploaded_image(), save=True)
		self.client.force_login(reporter)

		response = self.client.post(
			reverse('approve_found_item_image', args=(item.pk,)),
		)
		self.assertEqual(response.status_code, 403)
		item.refresh_from_db()
		self.assertFalse(item.image_approved)

		admin_user = User.objects.create_user(
			username='image-review-admin',
			email='image-review-admin@example.com',
			password=self.password,
		)
		admin_user.is_staff = True
		admin_user.save()
		self.grant_item_admin_permissions(admin_user, 'change_founditem')
		self.client.force_login(admin_user)

		dashboard = self.client.get(reverse('user_dashboard'))
		self.assertContains(dashboard, 'Image pending admin approval.')
		self.assertContains(dashboard, '>Approve image</button>')
		response = self.client.post(
			reverse('approve_found_item_image', args=(item.pk,)),
		)
		self.assertRedirects(
			response,
			reverse('user_dashboard'),
			fetch_redirect_response=False,
		)
		item.refresh_from_db()
		self.assertTrue(item.image_approved)
		self.client.logout()

		public_detail = self.client.get(
			reverse('found_item_detail', args=(item.pk,)),
		)
		image_url = reverse('found_item_image', args=(item.pk,))
		self.assertContains(
			public_detail,
			f'<img src="{image_url}"',
			html=False,
		)
		self.assertContains(
			self.client.get(reverse('browse_items')),
			f'<img src="{image_url}" alt="Blue water bottle" loading="lazy">',
			html=False,
		)
		image_response = self.client.get(image_url)
		try:
			self.assertEqual(image_response.status_code, 200)
			self.assertTrue(b''.join(image_response.streaming_content))
		finally:
			image_response.close()

	def test_replacing_an_approved_image_requires_new_approval(self):
		reporter = self.create_user()
		item = self.create_found_item(reporter, 'Blue water bottle')
		item.image.save('old-image.png', self.create_uploaded_image('old-image.png'), save=True)
		item.image_approved = True
		item.save(update_fields=['image_approved'])
		self.client.force_login(reporter)

		response = self.client.post(
			reverse('edit_found_item', args=(item.pk,)),
			{
				'item_name': item.item_name,
				'description': item.description,
				'category': item.category,
				'location': item.location,
				'date_found': item.date_found.isoformat(),
				'time_found': item.time_found.strftime('%H:%M'),
				'image': self.create_uploaded_image('replacement.png'),
			},
		)

		self.assertRedirects(
			response,
			reverse('user_dashboard'),
			fetch_redirect_response=False,
		)
		item.refresh_from_db()
		self.assertFalse(item.image_approved)

	def test_catalog_found_report_opens_its_item_details(self):
		user = self.create_user()
		item = self.create_found_item(user, 'Silver watch')

		response = self.client.get(reverse('browse_items'))

		self.assertContains(
			response,
			f'href="{reverse("found_item_detail", args=(item.pk,))}"',
			html=False,
		)
		self.assertContains(response, 'View details')

	def test_every_catalog_item_has_a_public_details_page(self):
		response = self.client.get(reverse('browse_items'))

		for index, report in enumerate(REPORTS):
			with self.subTest(item=report['title']):
				detail_url = reverse(
					'found_item_detail',
					args=(f'sample-{index}',),
				)
				self.assertContains(response, f'href="{detail_url}"', html=False)
				detail_response = self.client.get(detail_url)
				self.assertContains(detail_response, report['title'])
				self.assertContains(
					detail_response,
					report['category'].replace('&', '&amp;'),
				)
				self.assertContains(detail_response, report['building'])
				self.assertContains(detail_response, 'item-detail-card')
				self.assertContains(detail_response, 'class="primary-nav"')
				self.assertContains(detail_response, 'site-footer')
				self.assertContains(
					detail_response,
					'This sample listing has no reporter account.',
				)

	def test_homepage_limits_reports_and_browse_page_shows_the_full_catalog(self):
		user = self.create_user()
		for index in range(8):
			self.create_found_item(user, f'Campus item {index}')

		home_response = self.client.get(reverse('home'))
		self.assertContains(home_response, 'Showing 6 of 14 active reports')
		self.assertEqual(
			home_response.content.decode().count('class="report-card">'),
			6,
		)

		browse_response = self.client.get(reverse('browse_items'))
		self.assertContains(browse_response, 'Find what went missing.')
		self.assertContains(browse_response, '14 active reports')
		self.assertContains(browse_response, 'aria-current="page">Browse items</a>')
		self.assertEqual(
			browse_response.content.decode().count('class="report-card">'),
			14,
		)

		filtered_response = self.client.get(
			reverse('browse_items'),
			{'category': 'Keys'},
		)
		self.assertContains(filtered_response, '1 active reports')
		self.assertContains(filtered_response, 'Brass key ring with three keys')
		self.assertNotContains(filtered_response, 'Campus item 0')

	def test_browse_items_paginates_and_preserves_filters_and_sort(self):
		reporter = self.create_user()
		FoundItem.objects.bulk_create([
			FoundItem(
				reporter=reporter,
				item_name=f'Campus item {index:02d}',
				category='Accessories',
				location='Campus Center',
				date_found=date(2026, 11, 10),
			)
			for index in range(26)
		])
		expected_total = 26 + sum(
			report['category'] == 'Accessories'
			for report in REPORTS
		)
		query = {'category': 'Accessories', 'sort': 'oldest'}

		first_page = self.client.get(reverse('browse_items'), query)

		self.assertContains(first_page, f'{expected_total} active reports')
		self.assertEqual(
			first_page.content.decode().count('class="report-card">'),
			25,
		)
		self.assertContains(
			first_page,
			'category=Accessories&amp;sort=oldest&amp;page=2',
		)

		second_page = self.client.get(
			reverse('browse_items'),
			{**query, 'page': 2},
		)

		self.assertContains(second_page, f'{expected_total} active reports')
		self.assertEqual(
			second_page.content.decode().count('class="report-card">'),
			expected_total - 25,
		)
		self.assertContains(
			second_page,
			'category=Accessories&amp;sort=oldest&amp;page=1',
		)
		for index in range(26):
			item_name = f'Campus item {index:02d}'
			self.assertNotEqual(
				item_name in first_page.content.decode(),
				item_name in second_page.content.decode(),
				item_name,
			)

		search_response = self.client.get(
			reverse('browse_items'),
			{'q': 'Campus item 03'},
		)
		self.assertContains(search_response, '1 active reports')
		self.assertContains(search_response, 'Campus item 03')
		self.assertNotContains(search_response, 'Campus item 04')

	def test_invalid_item_detail_identifiers_return_not_found(self):
		self.assertEqual(
			self.client.get(reverse('found_item_detail', args=('not-an-id',))).status_code,
			404,
		)
		self.assertEqual(
			self.client.get(reverse('found_item_detail', args=('sample-99',))).status_code,
			404,
		)

	def test_found_item_detail_shows_information_and_private_request_prompt(self):
		reporter = self.create_user()
		requester = User.objects.create_user(
			username='item-owner',
			email='item-owner@example.com',
			password=self.password,
		)
		item = self.create_found_item(reporter, 'Silver watch')
		self.client.force_login(requester)

		response = self.client.get(reverse('found_item_detail', args=(item.pk,)))

		self.assertContains(response, 'Silver watch')
		self.assertContains(response, 'A reported campus item.')
		self.assertContains(response, 'Campus Center')
		self.assertContains(response, 'Request information privately')
		self.assertContains(response, 'name="message"')
		self.assertContains(response, 'Send private request')
		self.assertContains(response, 'name="submission_id"')
		self.assertContains(response, 'button.disabled=true;')
		self.assertNotContains(response, reporter.email)

		self.client.force_login(reporter)
		reporter_response = self.client.get(reverse('found_item_detail', args=(item.pk,)))
		self.assertContains(reporter_response, 'Silver watch')
		self.assertContains(
			reporter_response,
			'You reported this item, so you cannot send a request to yourself.',
		)

	def test_private_information_request_is_saved_and_only_shown_to_reporter(self):
		reporter = self.create_user()
		requester = User.objects.create_user(
			username='item-owner',
			email='item-owner@example.com',
			password=self.password,
		)
		item = self.create_found_item(reporter, 'Silver watch')
		detail_url = reverse('found_item_detail', args=(item.pk,))
		request_url = reverse('request_found_item_information', args=(item.pk,))
		self.client.force_login(requester)

		response = self.client.post(
			request_url,
			{'message': 'Could you tell me where you found this watch?'},
		)

		self.assertRedirects(
			response,
			detail_url,
			fetch_redirect_response=False,
		)
		inquiry = FoundItemInquiry.objects.get()
		self.assertEqual(inquiry.item, item)
		self.assertEqual(inquiry.requester, requester)
		self.assertEqual(inquiry.message, 'Could you tell me where you found this watch?')
		self.assertContains(self.client.get(detail_url), 'Your private request was sent')

		self.client.force_login(reporter)
		reporter_dashboard = self.client.get(reverse('user_dashboard'))
		self.assertContains(reporter_dashboard, 'Private information requests')
		self.assertContains(reporter_dashboard, 'Silver watch')
		self.assertContains(reporter_dashboard, requester.username)
		self.assertContains(reporter_dashboard, inquiry.message)

		self.client.force_login(requester)
		requester_dashboard = self.client.get(reverse('user_dashboard'))
		self.assertNotContains(requester_dashboard, inquiry.message)

	def test_repeated_private_request_submission_creates_only_one_message(self):
		reporter = self.create_user()
		requester = User.objects.create_user(
			username='item-owner',
			email='item-owner@example.com',
			password=self.password,
		)
		item = self.create_found_item(reporter, 'Silver watch')
		request_url = reverse('request_found_item_information', args=(item.pk,))
		payload = {
			'message': 'Could you tell me where you found this watch?',
			'submission_id': 'same-form-submission',
		}
		self.client.force_login(requester)

		first_response = self.client.post(request_url, payload)
		retry_response = self.client.post(request_url, payload)

		self.assertRedirects(
			first_response,
			reverse('found_item_detail', args=(item.pk,)),
			fetch_redirect_response=False,
		)
		self.assertRedirects(
			retry_response,
			reverse('found_item_detail', args=(item.pk,)),
			fetch_redirect_response=False,
		)
		self.assertEqual(
			FoundItemInquiry.objects.filter(item=item, requester=requester).count(),
			1,
		)

	def test_reporter_cannot_request_information_about_their_own_item(self):
		reporter = self.create_user()
		item = self.create_found_item(reporter, 'My own report')
		self.client.force_login(reporter)

		response = self.client.post(
			reverse('request_found_item_information', args=(item.pk,)),
			{'message': 'Tell me more.'},
		)

		self.assertRedirects(
			response,
			reverse('found_item_detail', args=(item.pk,)),
			fetch_redirect_response=False,
		)
		self.assertFalse(FoundItemInquiry.objects.exists())

	def test_private_request_requires_login_and_a_posted_message(self):
		reporter = self.create_user()
		item = self.create_found_item(reporter, 'Silver watch')
		request_url = reverse('request_found_item_information', args=(item.pk,))

		response = self.client.post(request_url, {'message': 'Tell me more.'})

		self.assertRedirects(
			response,
			f'{reverse("login")}?next={request_url}',
		)
		self.client.force_login(User.objects.create_user(
			username='item-owner',
			email='item-owner@example.com',
			password=self.password,
		))
		self.assertEqual(self.client.get(request_url).status_code, 405)
		response = self.client.post(request_url, {'message': ''})

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'id="message-errors"')
		self.assertFalse(FoundItemInquiry.objects.exists())

	def test_dashboard_lists_only_reports_owned_by_the_signed_in_user(self):
		user = self.create_user()
		other_user = User.objects.create_user(
			username='another-reporter',
			email='another-reporter@example.com',
			password=self.password,
		)
		owned_item = self.create_found_item(user, 'My blue umbrella')
		other_item = self.create_found_item(other_user, "Someone else's keys")
		self.client.force_login(user)

		response = self.client.get(reverse('user_dashboard'))

		self.assertContains(response, 'Your reports')
		self.assertNotContains(response, 'class="admin-indicator"')
		self.assertContains(response, 'My blue umbrella')
		self.assertNotContains(response, "Someone else's keys")
		self.assertContains(
			response,
			f'href="{reverse("edit_found_item", args=(owned_item.pk,))}">Edit</a>',
		)
		self.assertContains(
			response,
			f'action="{reverse("delete_found_item", args=(owned_item.pk,))}"',
			html=False,
		)
		self.assertNotContains(
			response,
			reverse('edit_found_item', args=(other_item.pk,)),
			html=False,
		)

	def test_user_can_edit_their_own_found_item_report(self):
		user = self.create_user()
		item = self.create_found_item(user, 'Old item name')
		self.client.force_login(user)
		edit_url = reverse('edit_found_item', args=(item.pk,))

		response = self.client.get(edit_url)

		self.assertContains(response, 'Edit found item')
		self.assertContains(response, 'value="Old item name"')
		response = self.client.post(edit_url, {
			'item_name': 'Updated item name',
			'description': 'Updated description.',
			'category': 'Keys',
			'location': 'Greenley Library',
			'date_found': '2026-11-11',
			'time_found': '15:45',
		})

		self.assertRedirects(
			response,
			reverse('user_dashboard'),
			fetch_redirect_response=False,
		)
		item.refresh_from_db()
		self.assertEqual(item.reporter, user)
		self.assertEqual(item.item_name, 'Updated item name')
		self.assertEqual(item.description, 'Updated description.')
		self.assertEqual(item.category, 'Keys')
		self.assertEqual(item.location, 'Greenley Library')

	def test_item_admin_can_edit_any_report(self):
		admin_user = self.create_user()
		admin_user.is_staff = True
		admin_user.save()
		item_owner = User.objects.create_user(
			username='report-owner',
			email='report-owner@example.com',
			password=self.password,
		)
		item = self.create_found_item(item_owner, 'Original item')
		self.grant_item_admin_permissions(admin_user, 'change_founditem')
		self.client.force_login(admin_user)

		response = self.client.post(
			reverse('edit_found_item', args=(item.pk,)),
			{
				'item_name': 'Admin-updated item',
				'description': 'Updated by an item administrator.',
				'category': 'Keys',
				'location': 'Greenley Library',
				'date_found': '2026-11-11',
				'time_found': '15:45',
			},
		)

		self.assertRedirects(
			response,
			reverse('user_dashboard'),
			fetch_redirect_response=False,
		)
		item.refresh_from_db()
		self.assertEqual(item.item_name, 'Admin-updated item')
		self.assertEqual(item.reporter, item_owner)
		dashboard_response = self.client.get(reverse('user_dashboard'))
		self.assertContains(dashboard_response, 'Report administration')
		self.assertContains(dashboard_response, 'All campus reports')
		self.assertContains(
			dashboard_response,
			'class="admin-indicator" role="img" aria-label="Administrator"',
			html=False,
		)
		self.assertContains(dashboard_response, 'Admin-updated item')
		self.assertContains(dashboard_response, 'Reported by report-owner')
		self.assertContains(
			dashboard_response,
			f'href="{reverse("edit_found_item", args=(item.pk,))}">Edit</a>',
		)
		self.assertNotContains(
			dashboard_response,
			reverse('delete_found_item', args=(item.pk,)),
			html=False,
		)
		self.assertEqual(
			self.client.get(reverse('admin:myapp_founditem_changelist')).status_code,
			200,
		)

	def test_users_cannot_edit_or_delete_another_users_report(self):
		user = self.create_user()
		other_user = User.objects.create_user(
			username='another-reporter',
			email='another-reporter@example.com',
			password=self.password,
		)
		other_item = self.create_found_item(other_user, 'Private report')
		self.client.force_login(user)

		edit_response = self.client.post(
			reverse('edit_found_item', args=(other_item.pk,)),
			{
				'item_name': 'Changed by another user',
				'category': 'Keys',
				'location': 'Greenley Library',
				'date_found': '2026-11-11',
				'time_found': '15:45',
			},
		)
		delete_response = self.client.post(
			reverse('delete_found_item', args=(other_item.pk,)),
		)

		self.assertEqual(edit_response.status_code, 404)
		self.assertEqual(delete_response.status_code, 404)
		other_item.refresh_from_db()
		self.assertEqual(other_item.reporter, other_user)
		self.assertEqual(other_item.item_name, 'Private report')

	def test_item_admin_can_delete_any_report(self):
		admin_user = self.create_user()
		admin_user.is_staff = True
		admin_user.save()
		item_owner = User.objects.create_user(
			username='report-owner',
			email='report-owner@example.com',
			password=self.password,
		)
		item = self.create_found_item(item_owner, 'Admin-managed report')
		self.grant_item_admin_permissions(
			admin_user,
			'change_founditem',
			'delete_founditem',
		)
		self.client.force_login(admin_user)
		dashboard_response = self.client.get(reverse('user_dashboard'))
		self.assertContains(dashboard_response, 'Admin-managed report')
		self.assertContains(
			dashboard_response,
			f'action="{reverse("delete_found_item", args=(item.pk,))}"',
			html=False,
		)

		response = self.client.post(
			reverse('delete_found_item', args=(item.pk,)),
		)

		self.assertRedirects(
			response,
			reverse('user_dashboard'),
			fetch_redirect_response=False,
		)
		self.assertFalse(FoundItem.objects.filter(pk=item.pk).exists())

	def test_user_can_delete_only_with_post(self):
		user = self.create_user()
		item = self.create_found_item(user, 'Report to delete')
		self.client.force_login(user)
		delete_url = reverse('delete_found_item', args=(item.pk,))

		get_response = self.client.get(delete_url)

		self.assertEqual(get_response.status_code, 405)
		self.assertTrue(FoundItem.objects.filter(pk=item.pk).exists())
		response = self.client.post(delete_url)

		self.assertRedirects(
			response,
			reverse('user_dashboard'),
			fetch_redirect_response=False,
		)
		self.assertFalse(FoundItem.objects.filter(pk=item.pk).exists())
		self.assertContains(self.client.get(reverse('user_dashboard')), 'Your found item report was deleted.')
