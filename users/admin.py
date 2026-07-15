from django.contrib import admin
from django.contrib.auth.models import User
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import UserProfile


class UserProfileInline(admin.StackedInline):
	model = UserProfile
	can_delete = False
	verbose_name_plural = 'profile'


class UserAdmin(BaseUserAdmin):
	inlines = (UserProfileInline,)
	list_display = ('username', 'email', 'first_name', 'last_name', 'is_staff', 'get_role')

	def get_role(self, obj):
		profile = getattr(obj, 'profile', None)
		return profile.role if profile else ''

	get_role.short_description = 'Role'


def activate_users(modeladmin, request, queryset):
	queryset.update(is_active=True)


def deactivate_users(modeladmin, request, queryset):
	queryset.update(is_active=False)


admin.site.unregister(User)
admin.site.register(User, UserAdmin)
admin.site.register(UserProfile)

admin.site.add_action(activate_users)
admin.site.add_action(deactivate_users)
